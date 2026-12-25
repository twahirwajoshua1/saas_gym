# 0073: Connections for other software (read-only API)

Date: 2026-12-25
Status: Built. Joshua: "connection for other software, that needs to be built".

- Settings → Connections (owner only): name the program ("Accounting"), press Make a
  key, copy it once. Only a hash is kept. Stop a key at any time.
- The program reads JSON with `Authorization: Bearer <key>`: members, memberships,
  payments and check-ins (dates from/to, at most a year; 500 rows a page).
- **Read only.** Nothing can be changed through it, so money records cannot be touched.
- A key reads its own gym only: a small database lookup finds the gym from the key's
  hash, then both tenant locks apply as for any page.
- The page warns that a key reads members' names and phones; giving one out is the
  owner's choice (and, under the data law, the owner's responsibility).
- Not built: pushing events to other software (webhooks), and writing through the API.
  Added when a real program needs them.
- **Standard and Premium only** (Joshua, question 43). A Basic gym sees what the plan
  adds; keys stop answering while a plan is unpaid or on Basic.
