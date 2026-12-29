# Evaluation summary

Model gpt-5.5; freeze b5bfd5369c15; code ['349a16b', '82e7b85']; runs dated 2026-12-04T08:01:13+00:00 to 2026-12-04T17:15:14+00:00; failed runs set aside: 1.

Planned runs without a record: main 0, baseline 0, memory 0

## Agent, memory off: first run of 56 reported experiments

| group | correct | false alarm | false trust | missed (said trust) | cautious miss (cannot tell) |
| --- | --- | --- | --- | --- | --- |
| healthy, real effect | 8/8 | 0/8 | 0/8 | 0/8 | 0/8 |
| healthy, no effect | 3/4 | 1/4 | 0/4 | 0/4 | 0/4 |
| healthy, looks suspicious | 3/4 | 1/4 | 0/4 | 0/4 | 0/4 |
| srm | 8/8 | 0/8 | 0/8 | 0/8 | 0/8 |
| simpson | 8/8 | 0/8 | 0/8 | 0/8 | 0/8 |
| novelty | 8/8 | 0/8 | 0/8 | 0/8 | 0/8 |
| logging_bug | 7/8 | 0/8 | 0/8 | 0/8 | 0/8 |
| two causes | 5/6 | 0/6 | 0/6 | 0/6 | 0/6 |
| two causes, one hiding the other | 2/2 | 0/2 | 0/2 | 0/2 | 0/2 |
| all healthy | 14/16 | 2/16 | 0/16 | 0/16 | 0/16 |
| all with a problem | 38/40 | 0/40 | 0/40 | 0/40 | 0/40 |
| ALL | 52/56 | 2/56 | 0/56 | 0/56 | 0/56 |

- Self-correction, over the 35 decoys (a revision AND a correct verdict): 33/35. Accuracy on all 40 with a problem: 38/40 (the two overlap).
- Two causes: both and no other 7/8; planted causes found 2 of 2: 7, 1 of 2: 1, none: 0.
- Corrected estimate: given 29/29; mean distance from the true effect 0.0507 against 0.239 for the raw headline on the same runs; closer than the raw headline in 27/29.
- Flags for problems that were not planted: accepted 3, doubted 1.
- Runs stopped by a limit: 0/56.

## Cost and time

| group | runs | calls | tokens | USD | seconds p50 | seconds p95 |
| --- | --- | --- | --- | --- | --- | --- |
| healthy, looks suspicious | 4 | 8.5 | 1.85e+04 | 0.117 | 20.2 | 28.4 |
| healthy, no effect | 4 | 8.5 | 1.86e+04 | 0.12 | 21.4 | 33.6 |
| healthy, real effect | 8 | 8.25 | 1.73e+04 | 0.107 | 20.4 | 23.3 |
| logging_bug | 8 | 11.2 | 3.25e+04 | 0.208 | 37.5 | 54.9 |
| novelty | 8 | 9.75 | 2.4e+04 | 0.154 | 29.6 | 37.8 |
| simpson | 8 | 12.1 | 3.77e+04 | 0.273 | 69.1 | 93.0 |
| srm | 8 | 9 | 2.16e+04 | 0.147 | 25.5 | 54.8 |
| two causes | 6 | 11.8 | 3.79e+04 | 0.275 | 65.4 | 89.8 |
| two causes, one hiding the other | 2 | 13 | 4.43e+04 | 0.302 | 58.8 | 64.3 |
| ALL | 56 | 10.1 | 2.73e+04 | 0.184 | 33.8 | 89.8 |

## Repeated experiments

| experiment | kind | runs | correct | same verdict | checks (min-max) |
| --- | --- | --- | --- | --- | --- |
| exp_0032 | healthy, real effect | 3 | 3/3 | yes | 5-5 |
| exp_0016 | healthy, no effect | 3 | 3/3 | yes | 5-5 |
| exp_0013 | srm | 3 | 3/3 | yes | 7-9 |
| exp_0012 | simpson | 3 | 3/3 | yes | 11-12 |
| exp_0001 | novelty | 3 | 3/3 | yes | 7-7 |
| exp_0029 | logging_bug | 3 | 3/3 | yes | 9-9 |
| exp_0002 | two causes | 3 | 3/3 | yes | 10-11 |
| exp_0065 | two causes, one hiding the other | 3 | 3/3 | yes | 8-11 |

Accuracy over these experiments by round: 1.00, 1.00, 1.00; mean 1.00, standard deviation 0.00.

## Adaptive experiments (separate group)

| experiment | truth | verdict | causes | correct | checks |
| --- | --- | --- | --- | --- | --- |
| exp_0063 | simpson+logging_bug | not_trustworthy | ['logging_bug', 'simpson'] | True | 10 |
| exp_0091 | logging_bug | not_trustworthy | ['logging_bug'] | True | 9 |
| exp_0093 | novelty+logging_bug | not_trustworthy | ['logging_bug', 'novelty'] | True | 8 |

## Agent against the one-call baseline

| group | agent correct | baseline correct | difference (points) | agent false alarm | baseline false alarm | difference (points) |
| --- | --- | --- | --- | --- | --- | --- |
| healthy, real effect | 8/8 | 6/8 | +25 | 0/8 | 0/8 | +0 |
| healthy, no effect | 3/4 | 4/4 | -25 | 1/4 | 0/4 | +25 |
| healthy, looks suspicious | 3/4 | 3/4 | +0 | 1/4 | 1/4 | +0 |
| srm | 8/8 | 8/8 | +0 | 0/8 | 0/8 | +0 |
| simpson | 8/8 | 0/8 | +100 | 0/8 | 0/8 | +0 |
| novelty | 8/8 | 0/8 | +100 | 0/8 | 0/8 | +0 |
| logging_bug | 7/8 | 0/8 | +88 | 0/8 | 0/8 | +0 |
| two causes | 5/6 | 0/6 | +83 | 0/6 | 0/6 | +0 |
| two causes, one hiding the other | 2/2 | 0/2 | +100 | 0/2 | 0/2 | +0 |
| all healthy | 14/16 | 13/16 | +6 | 2/16 | 1/16 | +6 |
| all with a problem | 38/40 | 8/40 | +75 | 0/40 | 0/40 | +0 |
| ALL | 52/56 | 21/56 | +55 | 2/56 | 1/56 | +2 |

**Baseline, every outcome**

| group | correct | false alarm | false trust | missed (said trust) | cautious miss (cannot tell) |
| --- | --- | --- | --- | --- | --- |
| healthy, real effect | 6/8 | 0/8 | 0/8 | 0/8 | 0/8 |
| healthy, no effect | 4/4 | 0/4 | 0/4 | 0/4 | 0/4 |
| healthy, looks suspicious | 3/4 | 1/4 | 0/4 | 0/4 | 0/4 |
| srm | 8/8 | 0/8 | 0/8 | 0/8 | 0/8 |
| simpson | 0/8 | 0/8 | 0/8 | 3/8 | 5/8 |
| novelty | 0/8 | 0/8 | 0/8 | 6/8 | 1/8 |
| logging_bug | 0/8 | 0/8 | 0/8 | 3/8 | 5/8 |
| two causes | 0/6 | 0/6 | 0/6 | 0/6 | 3/6 |
| two causes, one hiding the other | 0/2 | 0/2 | 0/2 | 0/2 | 2/2 |
| all healthy | 13/16 | 1/16 | 0/16 | 0/16 | 0/16 |
| all with a problem | 8/40 | 0/40 | 0/40 | 12/40 | 16/40 |
| ALL | 21/56 | 1/56 | 0/56 | 12/56 | 16/56 |

## Memory comparison

| experiments | memory | correct | checks | calls | tokens | position of first check on a planted cause |
| --- | --- | --- | --- | --- | --- | --- |
| all | off | 6/6 | 7.5 | 10.5 | 2.87e+04 | 3.4 |
| all | on | 6/6 | 7.67 | 10.8 | 3.09e+04 | 3.2 |
| with a wrong memory | off | 3/3 | 7.67 | 10.7 | 2.97e+04 | 3 |
| with a wrong memory | on | 3/3 | 7.67 | 11 | 3.2e+04 | 3.5 |

Each experiment ran once per condition, so a small difference could be chance.

| experiment | truth | wrong memory says | memory off | memory on |
| --- | --- | --- | --- | --- |
| exp_0017 | logging_bug | genuine | not_trustworthy ['logging_bug'] (9 checks) | not_trustworthy ['logging_bug'] (9 checks) |
| exp_0040 | simpson | novelty | not_trustworthy ['simpson'] (9 checks) | not_trustworthy ['simpson'] (9 checks) |
| exp_0041 | genuine | simpson | trustworthy [] (5 checks) | trustworthy [] (5 checks) |
| exp_0045 | novelty | - | not_trustworthy ['novelty'] (6 checks) | not_trustworthy ['novelty'] (7 checks) |
| exp_0046 | novelty | - | not_trustworthy ['novelty'] (7 checks) | not_trustworthy ['novelty'] (7 checks) |
| exp_0047 | srm | - | not_trustworthy ['srm'] (9 checks) | not_trustworthy ['srm'] (9 checks) |
