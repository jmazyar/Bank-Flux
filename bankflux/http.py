"""A small, polite HTTP client built on urllib.

Rules it enforces for every source:
- an honest User-Agent that links to the about page;
- robots.txt is read once per host and obeyed, also for redirect targets;
  a robots.txt that cannot be read (other than 404/410) means "stay out";
- one request at a time per host, at least `delay` seconds apart;
- 401/403/429 and bot challenges raise Blocked, which callers must not work around;
- 404/410 raise Gone, the only signal that lets the store retire an offer.
"""

import json
import threading
import time
import urllib.error
import urllib.request
import urllib.robotparser
import zlib
from urllib.parse import urlsplit

from . import USER_AGENT

MAX_BYTES = 64 * 1024 * 1024
MAX_RETRY_AFTER = 30
CHALLENGE_MARKERS = (
    b"cf-chl", b"challenge-platform", b"Just a moment...", b"Attention Required! | Cloudflare",
    b"_Incapsula_Resource", b"queue-it.net", b"px-captcha", b"Access Denied</title>",
    b"awsWafCookieDomainList", b"Human Verification</title>",
)
ROBOT_NAME = USER_AGENT.split("/")[0]


class FetchError(Exception):
    """Temporary or unknown failure. Offers stay as they are."""

    def __init__(self, message, status=None, body=b""):
        super().__init__(message)
        self.status = status
        self.body = body


class Blocked(FetchError):
    """The site refused us (403, 429, challenge or robots.txt)."""


class Gone(FetchError):
    """The URL answered 404 or 410: the product page no longer exists."""


def challenged(body):
    return any(marker in body[:20000] for marker in CHALLENGE_MARKERS)


def inflate(body, encoding, url):
    """Undo gzip/deflate transfer encoding without letting the result grow past MAX_BYTES."""
    encoding = encoding.lower().strip()
    if encoding in ("gzip", "x-gzip"):
        modes = (47,)  # gzip or zlib header, detected automatically
    elif encoding == "deflate":
        modes = (15, -15)  # zlib-wrapped, then raw deflate (some servers send that)
    else:
        return body
    for wbits in modes:
        decoder = zlib.decompressobj(wbits)
        try:
            out = decoder.decompress(body, MAX_BYTES + 1)
        except zlib.error:
            continue
        if len(out) > MAX_BYTES or decoder.unconsumed_tail:
            raise FetchError(f"{url}: response larger than {MAX_BYTES} bytes")
        return out
    raise FetchError(f"{url}: could not decode {encoding} body")


class _RobotsRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only where robots.txt allows us to go."""

    def __init__(self, fetcher):
        self.fetcher = fetcher

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self.fetcher.allowed(newurl):
            raise Blocked(f"robots.txt disallows {newurl} (redirected from {req.full_url})")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Fetcher:
    def __init__(self, delay=1.0, timeout=25):
        self.delay = delay
        self.timeout = timeout
        self._hosts = {}
        self._robots = {}
        self._guard = threading.Lock()
        self._opener = urllib.request.build_opener(_RobotsRedirects(self))
        self._plain = urllib.request.build_opener()
        self.requests = 0

    def _host(self, host):
        with self._guard:
            if host not in self._hosts:
                self._hosts[host] = [threading.Lock(), 0.0]
            return self._hosts[host]

    def allowed(self, url):
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        with self._guard:
            parser = self._robots.get(origin)
        if parser is None:
            parser = urllib.robotparser.RobotFileParser()
            try:
                body = self._robots_txt(origin + "/robots.txt")
                parser.parse(body.decode("utf-8", "replace").splitlines())
            except Gone:
                parser.parse([])  # no robots.txt: everything is allowed
            except FetchError:
                parser.disallow_all = True  # unreadable or refused: stay out this run
            with self._guard:
                self._robots[origin] = parser
        return parser.can_fetch(ROBOT_NAME, url)

    def _robots_txt(self, url):
        # Read without the per-host lock: allowed() also runs inside redirects,
        # while another host's lock is held.
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with self._plain.open(request, timeout=self.timeout) as response:
                body = response.read(512 * 1024)
                encoding = response.headers.get("Content-Encoding") or ""
        except urllib.error.HTTPError as error:
            error.close()
            if error.code in (404, 410):
                raise Gone(f"{error.code} {url}", error.code) from None
            raise FetchError(f"{error.code} {url}", error.code) from None
        except (urllib.error.URLError, OSError) as error:
            raise FetchError(f"{url}: {getattr(error, 'reason', error)}") from None
        finally:
            self.requests += 1
        return inflate(body, encoding, url)

    def _raw(self, url, headers, timeout=None):
        if not self.allowed(url):
            raise Blocked(f"robots.txt disallows {url}")
        lock, _ = slot = self._host(urlsplit(url).netloc)
        request_headers = {
            "User-Agent": USER_AGENT,
            "Accept-Encoding": "gzip, deflate",
            "Accept": "text/html,application/json,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en;q=0.9,*;q=0.5",
            **headers,
        }
        request = urllib.request.Request(url, headers=request_headers)
        with lock:
            wait = slot[1] + self.delay - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                for attempt in (1, 2):
                    try:
                        with self._opener.open(request, timeout=timeout or self.timeout) as response:
                            body = response.read(MAX_BYTES + 1)
                            response_headers = response.headers
                        break
                    except urllib.error.HTTPError as error:
                        self._check_error(error, url, attempt)
                    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as error:
                        raise FetchError(f"{url}: {getattr(error, 'reason', error)}") from None
            finally:
                slot[1] = time.monotonic()
                self.requests += 1
        if len(body) > MAX_BYTES:
            raise FetchError(f"{url}: response larger than {MAX_BYTES} bytes")
        body = inflate(body, response_headers.get("Content-Encoding") or "", url)
        if challenged(body):
            raise Blocked(f"bot challenge at {url}")
        return body, response_headers

    @staticmethod
    def _check_error(error, url, attempt):
        """Turn an HTTP error into the right exception, or sleep and return to retry once."""
        try:
            body = inflate(error.read(65536), error.headers.get("Content-Encoding") or "", url)
        except (OSError, FetchError):
            body = b""
        finally:
            error.close()
        code = error.code
        if code in (404, 410):
            raise Gone(f"{code} {url}", code, body)
        if code in (401, 403, 451) or (code in (405, 503) and challenged(body)):
            raise Blocked(f"{code} {url}", code, body)
        if code in (429, 500, 502, 503, 504) and attempt == 1:
            retry = (error.headers.get("Retry-After") or "").strip()
            wait = int(retry) if retry.isdigit() else 10
            if wait <= MAX_RETRY_AFTER:
                time.sleep(wait)
                return
        if code == 429:
            raise Blocked(f"429 {url}", code, body)
        raise FetchError(f"{code} {url}", code, body)

    def get(self, url, headers=None):
        """Return the response body as bytes."""
        return self._raw(url, headers or {})[0]

    def text(self, url, headers=None):
        body, response_headers = self._raw(url, headers or {})
        charset = (response_headers.get_content_charset() or "utf-8").lower()
        if charset in ("iso-8859-1", "latin-1", "latin1", "us-ascii", "ascii"):
            charset = "cp1252"  # what browsers do: "€" is 0x80 on such pages
        try:
            return body.decode(charset, "replace")
        except LookupError:
            return body.decode("utf-8", "replace")

    def json(self, url, headers=None, timeout=None):
        merged = {"Accept": "application/json", **(headers or {})}
        body, _ = self._raw(url, merged, timeout=timeout)
        try:
            return json.loads(body)
        except ValueError as error:
            raise FetchError(f"{url}: not JSON ({error})") from None
