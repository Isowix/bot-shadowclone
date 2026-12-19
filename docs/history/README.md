# Legacy quality raw results

`legacy-quality-raw.txt` is the unmodified unittest output of `tests.test_quality_http`, `tests.test_quality_privacy`, and `tests.test_quality_batch` before those assertions were repaired to the current contract.

That log is history. It is not a pass. The failures in it expected an error-body excerpt, an allowlisted field diagnosis, and an OpenAI `messages` body. The repaired tests check status plus `unavailable`, no body values, and the native body without `messages`.
