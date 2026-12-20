# Results

[Methods](METHODS.md) · [Numeric summary](reference/summary.json) · [Reproduce](README.md)

## Import order

Of 477 GRH modules, 416 had at least two internal imports. In **296 lists**, every internal import matched a standalone resolution module at the standard threshold. The comparison substitutes the matched names in the original order.

| Threshold | Matched module pairs | Eligible lists | Alphabetical before | Alphabetical after |
| --- | ---: | ---: | ---: | ---: |
| Strict | 409 | 99 | 26 | 98 |
| Standard | 452 | 296 | 39 (13.2%) | 281 (94.9%) |
| Relaxed | 471 | 403 | 39 | 364 |

All 39 originally alphabetical lists stayed alphabetical. Another 242 became alphabetical. The 296 lists contained 347 distinct targets. The most frequent appeared in 217 lists.

Of the 15 remaining lists, 14 began with the matching standalone module’s complete alphabetical list of internal imports. All 56 extra imports pointed to modules also imported indirectly. The last list had the same two targets in the same nonalphabetical order in both releases.

## Line lengths

The comparison replaces aligned GRH tokens with standalone resolution tokens and keeps GRH whitespace.

| Sample | Blocks | Lines | Over 100 before | Over 100 after | Maximum before → after |
| --- | ---: | ---: | ---: | ---: | ---: |
| GRH and standalone resolution | 5,689 | 76,554 | 5,834 (7.6%) | 119 (0.16%) | 208 → 128 |
| All four [trees](METHODS.md#inputs) | 5,522 | 72,373 | 5,072 (7.0%) | 0 | 208 → 100 |
| Four-way matches with identical GRH and standalone spacing | 5,518 | 72,311 | 5,069 | 0 | 208 → 100 |

Of 448 four-way file matches, 435 contained matching blocks. In the four-way sample, 2,141 blocks contained at least one GRH line over 100 characters.

## Shuffles

| Measurement | Observed | Minimum of 500 trials | Median | Maximum |
| --- | ---: | ---: | ---: | ---: |
| Alphabetical lists after substituting module names | 281 | 36 | 63 | 108 |
| Lines over 100 after substituting token lengths in four-way matches | 0 | 237 | 278 | 324 |

## Names in four-way matches

- The final word of the declaration name differed between GRH and standalone resolution in 4,017 of 5,522 blocks. The GRH word was longer in 3,640.
- Of 163 standalone heading names used in multiple files, 98 matched multiple GRH names across files. Within a single standalone file, each matched one GRH name.
- Of 4,667 candidate arithmetic codes, 98 had a unique reading in other files. That reading matched the standalone spelling in all 1,393 testable occurrences.
