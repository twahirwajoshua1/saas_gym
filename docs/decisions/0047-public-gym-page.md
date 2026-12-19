# 0047 — A public page for each gym

Date: 2026-12-18.

- Each gym can have a public page at `/g/<short address>/`. It is served by the
  app and reads live data, so a price change shows at once. No exported files.
- It shows the gym's name, about text, hours, address, a directions link, call
  and WhatsApp buttons (the gym's own number), photos, logo, and the same prices,
  massages and classes as the join page. Every price links into sign-up.
- Nothing personal is shown or collected. No contact form: WhatsApp instead.
- The short address lives on `Gym.site_slug` (the page is found by it before the
  gym is known). It is 3 to 40 small letters, digits and single hyphens, unique,
  not a system word. The page's other settings are on `PortalSettings`.
- Owner only. The page is off until switched on, and cannot be switched on
  without an address. Clearing the address frees it.
- No new gym-owned table, so no new row-level-security policy.
- The gym's own domain (`uptownngym.rw`) is not built: open question 24.

## Added 2026-12-19: the week's classes

The page also lists the next 7 days of classes (day, time, places left), when the classes
application is on. A class with a session price leads into class sign-up. No coach and no
member is named. Called-off, no-longer-taught and already-closed classes are left out. There
is no embedded map: "Get directions" opens the map app, so visitors' details are not sent to
a map company just by opening the page.
