"""Euro reference rates from the European Central Bank (free, no key)."""

import xml.etree.ElementTree as ElementTree

ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"


def ecb_rates(fetcher):
    """Return {"date": "YYYY-MM-DD", "rates": {"USD": 1.08, ...}} with EUR = 1."""
    root = ElementTree.fromstring(fetcher.get(ECB_URL))
    rates, date = {"EUR": 1.0}, None
    for cube in root.iter():
        if cube.tag.endswith("Cube"):
            if "time" in cube.attrib:
                date = cube.attrib["time"]
            if "currency" in cube.attrib:
                rates[cube.attrib["currency"]] = float(cube.attrib["rate"])
    if len(rates) < 10 or not date:
        raise ValueError("ECB file had no rates")
    return {"date": date, "rates": rates, "source": ECB_URL}
