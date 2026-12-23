"""Static site generator: data/ + curated/ -> dist/.

    python -m bankflux.site            # writes dist/
    python -m bankflux.site --serve    # writes dist/ and serves it on http://127.0.0.1:8000

Pages are plain HTML with every offer rendered on the server, so the site works
and is indexable without JavaScript. assets/app.js only filters, sorts and
compares the cards that are already on the page. All links are relative, so the
same output works at https://jmazyar.github.io/Bank-Flux/ and on localhost.
"""
