# Carrier APIs: what a scanned tracking number gets a mailroom

Researched 2026-10-08 from the carriers' published specs (FedEx Track v1 JSON schema, UPS
`Tracking.yaml`, USPS tracking v3/v3r2 YAML, DHL Unified track v1.5.8) and the aggregators'
API references. Sandbox probe: `carriers/probe.py` (keys in `secrets/carriers.env`).

## Recipient name: not from the carrier, for a receiving mailroom

| Carrier | Recipient name field | Who gets it |
|---|---|---|
| FedEx | None. `recipientInformation` is address only | Nobody via Track; detailed signature POD needs the shipper/payer account |
| UPS | `packageAddress[].name` (ship-to) | Only a "party to the package": shipper, or UPS My Choice (Home / **Business Inbound**) |
| USPS | None | Since 2026-04-01, tracking needs the barcode's Mailer ID to be yours, or a paid IP agreement |
| DHL | `details.receiver` / `consignee` | Controlled data; terms require the sender's (and consignee's) consent if you're neither |

The only name every carrier returns is who signed at delivery, which for inbound mail is the
mailroom itself. So the recipient comes from the label: OCR of the SHIP TO block, the UPS
MaxiCode / FedEx PDF417 2D barcode, then a match against the directory.

The one exception worth pursuing: UPS My Choice for Business (Inbound) makes the mailroom a
party to every UPS package addressed to the site, unlocking name, street, and signature.

## FedEx sandbox result (2026-10-08)

Four scenario numbers, all HTTP 200. Recipient: `recipientInformation.contact` is present but
empty (`{}`), and the address is city/state/country only (no street). Weight on every package;
dimensions only on the label-created one (10 x 6 x 6 in); `specialHandlings` gave
`ADULT_SIGNATURE_REQUIRED` on the in-transit one; `deliveryDetails.receivedByName` held
"Signature not required" / "Signature release on file", not a person. Raw replies in
`.scratch/carriers/`.

UPS: on hold (2026-10-08). The developer-account signup failed; not retried. UPS findings
above come from the published spec only, not a sandbox call.

## What the APIs do add

| | Weight | Dimensions | Service | Signature / handling flags | Destination |
|---|---|---|---|---|---|
| FedEx | yes | yes | yes | `specialHandlings[]` | street + city |
| UPS | yes | yes | yes | `additionalServices[]` | city/ZIP (street if party) |
| USPS | no | no | `mailClass` | `services[]` | v3: city/ZIP; v3r2 removed it |
| DHL | yes | yes | yes | `valueAddedServices` | controlled |

## Aggregator or direct

**Direct, for FedEx and UPS. Skip USPS. DHL optional.** Reasons:

- No aggregator returns the recipient name either (their name fields echo what *you* sent
  when creating the tracker), so they don't solve the main problem.
- Weight/dims via aggregators are thinner: EasyPost weight only; Shippo weight/dims for
  UPS/FedEx only behind a flag; Ship24 none; AfterShip needs the $59/mo plan; 17TRACK has them
  but no test mode. Aggregators also note some carriers gate third-party tracking.
- FedEx and UPS direct are free, have sandboxes (FedEx scenario-keyed numbers, UPS CIE fixed
  sample), and are the only route to UPS My Choice data.
- USPS: no weight/dims/name, and the Mailer ID rule blocks inbound packages.
- An aggregator is still the cheap answer for *carrier detection and status* across the long
  tail (Amazon, OnTrac, regionals); EasyPost has free test-mode magic numbers. Add it later
  if status for those carriers matters.

## Sandbox

`carriers/probe.py` calls the FedEx sandbox (delivered/in-transit/label-created numbers), UPS
CIE, DHL, and EasyPost test mode, saves raw replies to `.scratch/carriers/`, and prints each
field above as present or absent. Not run yet: needs developer-portal keys (FedEx, UPS, DHL,
EasyPost signups; DHL apps are approved manually, ~250 calls/day).

Terms to respect: UPS restricts the API to users who ship with UPS and revokes for data
mining; DHL requires consent when you're neither sender nor consignee.
