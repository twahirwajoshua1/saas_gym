# 0039: Three ways in, all on by default

A person gets into the gym in any of three ways:

1. **Reception scans them** (their QR code on the phone). Always works; it is
   the fallback when a phone or the tablet fails, so it is not a switch.
2. **They scan the printed card** on the wall.
3. **They scan the code on the door tablet.**

2 and 3 are switches (`card_scan_on`, `tablet_scan_on`), both on unless the
gym switches one off in Settings → Members' app. Before, a gym picked only one
of 2 or 3; that was never a decision against the other, so existing gyms got
both. A gym that had chosen desk only keeps both off (migration members.0030).
Replaces the single "how members check in" choice in decision 0035.
