# Research — options compared (checked 2026-12-29)

Amazon offers no public API for making an existing Echo speak
arbitrary text or for creating/editing/deleting routines.
Third-party skills cannot make real announcements. Full control
therefore means Amazon's private Alexa-app API (unofficial), or
accepting a limited official route.

| Option | Speak/announce | Routine edit | Limits/cost at check date | Risk |
|---|---|---|---|---|
| Voice Monkey | Dynamic TTS | No; routine triggers only | Free: 5 speakers, 3 triggers, 200 requests/mo; paid tiers raise limits | Official skill, lower account risk; quota and third-party dependence |
| **This project (stripped alexapy fork)** | Yes | Yes, via private behaviors API | No service fee; local rate caps apply (60 sends/day by default) | Unofficial API, broad token, Amazon may cut access |
| python-amazon-echo | Yes | Run only | Free | Beta at check date; required Python 3.14 |
| Home Assistant Alexa integrations | Speak/announce notify | No routine editing | Free; needs Home Assistant running | Same private API underneath; heavier platform |
| Official Smart Home Skill (virtual devices) | Fixed routine text only | No; routines made by hand in Alexa app | Free dev account + hosting | Official and safest; one routine per scene |
| Alexa Voice Service | Builds Alexa into your own device; does not control an existing Echo | No | Dev account | Wrong tool for controlling an Echo |
| Matter / local control | No Echo speech API | No | — | Not applicable |
| Rooted Echo firmware | Local assistant, replaces Alexa | No | Needs supported hardware + always-on controller | Warranty/brick risk, loses Alexa |

Prices, limits, and project status above were checked on
2026-12-29 and may have changed. "No service fee" does not mean
unlimited: Amazon throttling, this project's local caps, and
possible account action all apply.

Conclusion: the stripped-fork route was chosen because it is the
only one found that combines dynamic speech, routine editing, no
extra hardware, and no dependence on a third-party service —
accepting the unofficial-API risk documented in SECURITY.md.
