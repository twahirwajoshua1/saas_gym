# 0034 — Usernames, and only the platform administrator resets passwords

Date: 8 December 2026

## What was decided

- **Everyone who signs in has a username**, except members (who have no login).
  That is platform administrators, owners, managers, receptionists, trainers and
  massage therapists. It is made from the name (`aline.uwase`), lower case,
  accents removed. Unique across the whole platform, because there is one
  sign-in page for every gym; a taken name gives the newer person a number
  (`aline.uwase2`).
- **Company officers sign in with their email** (or their username). The
  screens that register a company ask for it.
- **Phone numbers no longer sign anyone in.** They stay for contact and for
  finding members at the desk.
- **Only the platform administrator resets passwords or changes a username**,
  from the Accounts screen. Owners and managers lost the button. Owners still
  add their own staff and see the username and first temporary password.
- **3 wrong passwords lock that username (or email) for 15 minutes**, never a
  network or a device. The message says to contact the platform administrator.
- **A sign-in log** records every sign-in, wrong password, lock, unlock, reset
  and username change, kept 12 months. Only the platform administrator reads it.
- Cloudflare Access (email codes in front of the app) was removed: the app's own
  sign-in page is the only door, as in any normal product.

## Why

Staff change phones and SIM cards; their login should not. Knowing someone's
phone number should not be enough to start guessing their password. One person's
mistakes must not lock out a whole gym sharing one Wi-Fi.

## What it costs

A forgotten username or password always needs the administrator. That is
deliberate for now and is open question 1 in `open-questions.md`.
