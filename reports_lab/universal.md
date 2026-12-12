# Universal model fitted to lab

**Deployable: NO**

* data TOO_SMALL: only 45 windows (a model needs at least 50); only 1 active days (want 14+); only 1 of 7 weekdays seen
* too little data to hold out a later period: false alarms were not measured

Base model `artifacts/universal`; 45 windows, 1 users, 1 days; verdict on the data: TOO_SMALL.
Alert thresholds: 14 out-of-sample windows: too few to calibrate, universal thresholds kept.

Attacks caught on real traffic: unknown. The logs contain none that are labelled.

EXPECTED_MANIFEST_SHA256: `b9ab8e393cf5dd0d1cde4f702a2633212c0ca94911dbef19c02758586c762ada`
