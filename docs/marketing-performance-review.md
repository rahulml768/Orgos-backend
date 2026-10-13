# Results-informed Marketing priorities

At a new weekly mission review, Marketing reads two adjacent seven-day periods from
connected GA4 and Search Console. GA4 uses complete days in the property timezone;
Search Console excludes today and the latest three days and uses UTC date boundaries.
GA4 resolves a property whose web stream matches the company website; Search Console
uses the verified site matching that website. Unmatched/unreadable reports produce
limitations rather than simulated results. Existing report callers keep their defaults.

Comparisons require identical source IDs and finite nonnegative values. GA4 sessions,
active users and pageviews and Search Console aggregate clicks/impressions are recorded
with source IDs and window descriptions. A zero prior value has no percentage change.
No causal performance claim or revenue attribution is implied by these comparisons.

The director receives this evidence when selecting the next weekly mission. Priority
changes must reference existing unstarted plan task IDs and observed metric IDs. Valid
changes reorder the selected weekly work; dates, dependencies, approval policies and
budgets remain governed by existing mission execution. The original onboarding plan
is retained. Evidence and recommendations are persisted in the weekly signal and
shown in the existing department report. Missing evidence does not authorise changes.
This does not automatically change reviewed foundation documents or paid campaigns.

Deploy the backend and connect the appropriate Google accounts to activate real
report reads. Offline tests verify boundaries with mocked reports; live performance
quality and account permissions still need a connected environment.

GA4 website matching uses the official [DataStreams list API](https://developers.google.com/analytics/devguides/config/admin/v1/rest/v1beta/properties.dataStreams/list).
