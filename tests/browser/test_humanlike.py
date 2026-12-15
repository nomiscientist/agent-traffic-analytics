"""The humanlike visitor of tests/browser/drive.mjs presses what it aims at, even on a slow machine.

Playwright's mouse wheel returns before the page has scrolled. Where the page shows the scrolling only after the
visitor's pause, a box measured then is where the element was before, and a press there lands beside it. On GitHub's
macOS runners the humanlike walk waited 30 s for /demo/done in vain; here, with the scrolling shown late, the old walk
never reached it either, as a press landed beside a checkout field and the checkout refused the order.

The walk runs here on pages that show each wheel's scrolling late, and whose checkout moves its content down once while
the pointer is on its way to the first field (drive.mjs's late-scroll scenario, humanlike.mjs). It must open every page
of its walk up to /demo/done and press each of its targets once, in order, and on it. It must aim once at each target,
as each wheel waits until the page shows its scrolling, and again only at the field the page moved under the pointer.
The pages must have shown wheels' scrolling late: else the scenario would be the humanlike walk again.

Skipped, saying what is missing, without node, playwright-core or Chromium (see harness.py).
"""
import unittest

from . import harness

PAGES = ["/demo", "/demo?q=classic", "/demo/product?id=classic-tee", "/demo/cart", "/demo/checkout", "/demo/done"]
CHECKOUT_FIELDS = ["email", "fullname", "address", "city", "postcode", "cardname", "cardnumber", "expiry", "cvc"]
CLICKS = ["#q", ".search button[type=submit]", '.card h3 a[href$="id=classic-tee"]', 'label:has(input[value="Blue"])',
          "#size", "#add", ".cartlink", "#checkout", *(f"#{field}" for field in CHECKOUT_FIELDS), "#agree", "#place"]
MOVED = "#email"  # the checkout's first field: the page moves its content once the pointer is on its way there


class LateScroll(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        lacking = harness.missing()
        if lacking:
            raise unittest.SkipTest("browser tests need " + "; ".join(lacking))
        cls.log = harness.run("late-scroll:1", harness.out_dir("late-scroll"))[1]["late-scroll-1"]

    def test_the_walk_opens_every_page_up_to_the_done_page(self):
        self.assertEqual(self.log["pages"], PAGES)

    def test_it_presses_each_of_its_targets_once_in_order(self):
        self.assertEqual([click["selector"] for click in self.log["clicks"]], CLICKS)

    def test_each_press_comes_down_on_its_target(self):
        self.assertEqual([click["selector"] for click in self.log["clicks"] if not click["hit"]], [])

    def test_it_aims_once_at_each_target_and_again_at_the_field_the_page_moved(self):
        aims = {click["selector"]: click["aims"] for click in self.log["clicks"]}
        self.assertEqual(aims, {**dict.fromkeys(CLICKS, 1), MOVED: 2})

    def test_its_pages_showed_wheels_scrolling_late(self):
        self.assertGreater(self.log["lateScrolls"], 0)


if __name__ == "__main__":
    unittest.main()
