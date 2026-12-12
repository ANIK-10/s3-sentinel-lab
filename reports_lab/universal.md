# Universal model fitted to lab

**Deployable: NO**

* data TOO_SMALL: only 45 windows (a model needs at least 50); only 1 active days (want 14+); only 1 of 7 weekdays seen
* too little data to hold out a later period: false alarms were not measured

Base model `artifacts/universal`; 45 windows, 1 users, 1 days; verdict on the data: TOO_SMALL.
Alert thresholds: 14 out-of-sample windows: too few to calibrate, universal thresholds kept.

Attacks caught on real traffic: unknown. The logs contain none that are labelled.

EXPECTED_MANIFEST_SHA256: `7b1d934ed75a0458b0e60828341c814d0b781b9544e819ff70483598ec65e88c`
