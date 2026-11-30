# Weights version 2: formula V5 (formula-v5-2026-11-30)

**Why:** under weights v1 (`step7-2026-11-26`), 171 jobs shared the top score of 2.00, and 76% of promoted jobs
shared their score with another job. The cause:
- the gap counted only skills under the cover bar;
- the calibration had set the gap weight to 0.

So every job that cleared every skill scored the same. The owner's original design (2026-09-07) counted every
skill short of a full match.

**The experiment:**
- Six versions of the gap and fit rules (options added in #193):

  | Version | Gap counts | Gap averaged per skill | Skill levels |
  |---|---|---|---|
  | V1 (v1) | skills under the bar | no | off |
  | V2 (the original) | every skill short of a full match | no | off |
  | V3 | short of full | yes | off |
  | V4 | short of full | no | on |
  | V5 | short of full | yes | on |
  | V6 | under the bar | yes | on |

- Every version tuned the same knobs over the same grid (domain weight, gap weight, cover bar, good-to-have factor,
  domain steps).
- Each was tested on the owner's 49 blind ratings in two ways:
  - 5-fold cross-validation repeated 20 times, each fold tested on jobs it was not tuned on;
  - with no tuning at all.
- 90% intervals come from a paired bootstrap over jobs.
- The decision rule was fixed before the results: a version beats another only when the whole interval of the
  difference is above 0. Among the unbeaten versions, the one with the fewest promoted jobs sharing a score wins.

**Results** (pairwise agreement with the ratings; a tied score counts half):

| Version | Cross-validated | No tuning | Apply vs skip | Promoted sharing a score | Tied at the top |
|---|---|---|---|---|---|
| V1 (v1) | 0.691 | 0.717 | 0.787 | 1,390 of 1,831 | 171 |
| V2 (original gap) | 0.672 | 0.683 | 0.767 | 195 of 1,790 | 10 |
| V3 | 0.681 | 0.713 | 0.780 | 175 of 1,832 | 10 |
| V4 | 0.684 | 0.699 | 0.783 | 94 of 1,306 | 1 |
| **V5** | **0.719** | 0.731 | **0.844** | **75 of 1,126** | **1** |
| V6 | 0.714 | 0.733 | 0.835 | 329 of 1,156 | 95 |

- V5 beats V2 outside chance (+0.046, interval +0.005 to +0.093).
- No version beats V1 outside chance with 49 ratings.
- V5 is unbeaten and leaves the fewest ties, so it is chosen.
- The original gap summed over 12+ skills punishes a job for a long skill list; averaging per skill removes that.

**Weights v2:**

| Knob | Value |
|---|---|
| w_domain | 1.0 |
| w_skills | 1.0 |
| w_gap | 0.25 |
| gap_scope | short_of_full |
| gap_per_skill | true |
| level_factor | production 1.0, built-with 0.9, learned 0.75 |
| cover_bar | 0.593333 |
| good_to_have_factor | 0.4 |
| domain steps | backend 0.5, data/ml 0.5, generic_swe 0.25 |
| apply_line | 1.326968 |

On today's pool of 2,695 clean scored jobs:
- 1,126 jobs are promoted (v1: 1,754 at the time);
- the largest group sharing a score is 6;
- the 500 best jobs have 492 different scores.
