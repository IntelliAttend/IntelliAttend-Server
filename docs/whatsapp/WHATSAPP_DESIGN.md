# WhatsApp in IntelliAttend — channel design

WhatsApp is the notification channel, not the product. The product is the
attendance workflow; WhatsApp is the delivery layer parents already check
many times a day.

> **Verification status:** written 2026-12-11 from research gathered while
> Meta's docs were unreachable (JS-rendered pages, no search provider).
> Rules and pricing below reflect WhatsApp Business Platform knowledge that
> must be re-verified against Meta's live docs before Meta onboarding:
> - Pricing: https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing
> - Templates: https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/overview
> - Authentication templates: https://developers.facebook.com/documentation/business-messaging/whatsapp/templates/authentication-templates
>
> Verify before quoting rates or submitting templates: current India
> per-message rates, latest authentication-template format rules, and
> Meta's current utility vs marketing classification for exam/fee content.

## Use cases (by Meta template category)

| Use case | Category | Notes |
|---|---|---|
| Guardian phone verification (OTP) | **Authentication** | Fixed format: `{{code}} is your verification code`, 5-min expiry, no promo content. Cheapest category, highest delivery priority. |
| Absence alert | Utility | Factual only: student, class, date. Send the same morning; spread sends (rate limits by number tier). |
| Holiday / event notice | Utility | Informational = utility. The moment copy promotes ("Admissions open!") it is Marketing (~7× cost) and risks the number's quality rating. |
| Exam alert | Utility | Dates, venue, admit-card availability. Time-sensitive facts, no promotional framing. |
| Fee due reminder | Utility | Transactional reminder to opted-in parents. |

Cross-cutting rules:

- **Opt-in first.** The admission guardian-OTP verification doubles as
  consent; the wizard tells the guardian the number locks on the admission.
  Long term, store opt-in timestamp + wording for audit.
- **Template pre-approval.** Templates are submitted once and approved
  (hours–days). Catalog lives in `backend/app/services/whatsapp_templates.py`;
  every entry starts `draft`. The Messaging screen shows category + status.
- **24-hour service window.** Free-form replies only within 24h of the
  parent's last message; otherwise templates.
- **Per-message pricing** (since 2025-07-01 utility/auth are charged per
  message delivered, not per conversation) — verify current rates above.
- **Quality rating & tier.** Blocks/low engagement lower throughput and can
  delay alerts. Cap sends, make alerts genuinely wanted, easy opt-out
  (DND registry exists server-side for SMS and ad-hoc WhatsApp).
- **One sender per college.** College-branded display name; parents trust
  the college's name, not a third-party's.

## What is built now (OpenWA gateway)

Delivery today runs through the self-hosted OpenWA gateway
(`OPENWA_ENABLED`, see `backend/app/services/whatsapp_service.py`), not the
official Meta Cloud API. Templates are therefore rendered as text and sent
through the gateway; categories/statuses in the catalog are the Meta design
to submit against at onboarding.

- `POST /api/v1/admissions/guardian-otp/send|verify` — 6-digit code,
  SHA-256 hashed in Redis (tenant-namespaced, 5-min TTL, 5-attempt lockout),
  WhatsApp first with **SMS fallback** (`guardian_otp_service.py`). This is
  the endpoint the admission wizard already calls. If the number is not on
  WhatsApp (feature phones), SMS still delivers the code.
- `GET /api/v1/whatsapp/templates`, `POST /api/v1/whatsapp/send-template`
  — catalog + render-and-send, DND-respecting, optional SMS fallback.
- `POST /api/v1/whatsapp/send-text` — ad-hoc message with optional SMS
  fallback. Institution-admin Communication & admin → Messaging screen:
  channel choice (SMS|WhatsApp), gateway status card, per-event channel
  switches, template catalog.

## Design decisions

1. **Fallback chain WhatsApp → SMS** for critical messages (codes, absence,
   exam changes). WhatsApp delivery is not guaranteed for numbers not on
   WhatsApp.
2. **Absence-only by default.** A daily "present" digest for every student
   is volume × ~220 days; if offered, it is a paid add-on tier. Absence
   alerts are what parents actually want.
3. **Template library as a feature.** Pre-built templates a college enables
   in one click, instead of every college fighting Meta approval alone.
4. **No marketing templates in IntelliAttend.** Promotions stay out; they
   risk re-categorization and quality-rating drops for utility senders.

## Communication foundation (built)

WhatsApp is one channel of the **Communication** module (WhatsApp, SMS,
email, app push to Parent/Faculty apps). Two admin levels control it:

- **Super admin (platform)** sets, per institution, which channels are on
  and the monthly quota per external channel. Stored in
  `institution_modules.config["communication"]` on the `notifications`
  row; plan quotas (`plan_definitions`) are the fallback default. Edited
  from the platform tenant view → Communication tab.
- **Institution admin** works inside that allowance on the Communication
  screen (send, templates, per-event routing, campaigns, DND).

Enforcement lives in `MessagingService.assert_can_send` — every send path
(SMS, WhatsApp admin sends, email, FCM fan-out) checks channel + quota
and raises `CHANNEL_DISABLED` / `QUOTA_EXCEEDED` (403). Guardian OTP and
faculty PIN are quota-exempt but still respect a disabled channel.
Delivery attempts are logged per channel (`sms_messages`,
`whatsapp_messages`, `email_messages` — migration `l6b9c4d5e6f7`), which
is also what the monthly quota counts. No config row = previous
behaviour (all channels on, unlimited).

Pricing verified against Meta's rate card (1 Oct 2026): India utility and
authentication ₹0.115/message, marketing ₹0.8631, charged per delivered
message.

## Next steps

1. Verify pricing + authentication-template rules on Meta's docs (links
   above) when reachable; update the catalog bodies if Meta's fixed format
   differs.
2. Wire absence alerts: on attendance finalization, send `absence_alert`
   to the verified guardian phone (WhatsApp → SMS fallback), spread over
   minutes, skip DND. This needs the persisted opt-in (see below).
3. Persist opt-in: `guardian_otp_verifications` table (phone, verified_at,
   template wording version, institution) so consent is auditable.
4. WhatsApp delivery log table (parity with `sms_messages`) before bulk
   campaigns.
5. Meta Cloud API onboarding per college (own WABA, display name/logo,
   template submission from the catalog) when a college goes live on the
   official platform.
