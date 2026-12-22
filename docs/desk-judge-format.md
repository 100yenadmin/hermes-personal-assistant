# Desk judge JSON Lines formats

Both formats use UTF-8 JSON Lines, with one JSON object per line. A reader can
use any JSON parser. Readers must ignore unknown fields. A breaking change
raises the number after the slash in `format`. Timestamps use ISO 8601 in UTC.

## Captured turn

| Field | Meaning |
| --- | --- |
| `format` | `pa-desk-turn/1` |
| `at` | Capture time |
| `session_id` | Hermes session identifier |
| `turn_id` | Hermes identifier of the finished turn |
| `source` | Desk source key for the assistant message |
| `reply` | Masked assistant reply, at most 8,000 characters. Text is saved in Unicode NFKC form, and digits of other scripts as ASCII digits |
| `reply_truncated` | Whether the reply exceeded the character limit before or after masking |
| `desk_recorded` | Whether a desk recording operation succeeded during the turn. Used for offline rule replay |
| `open_rows` | Array of open rows with `id` (desk row ID), `title`, `deliverable` (outcome owed), `counterparty` (party involved), `loop_kind` (desk category), `next_at` (chase or next date), and `source_ref` (origin link or key) |
| `deliveries` | Array of successful same-turn deliveries with `id` (`delivery-1`, `delivery-2`, unique within the turn), `tool` (sender tool name), `target` (recipient), `text` (first 300 characters after masking), and `receipt_id` (reported receipt or tool call ID, often masked) |

Unavailable row and delivery values are JSON `null`. The user message is
omitted. For both captured and labelled inputs, the model receives only
`reply`, `reply_truncated`, `open_rows`, and `deliveries`, in that order.
Nested keys use the order in the table. Missing values appear as `null`.
Missing collections default to empty arrays.

```json
{"format":"pa-desk-turn/1","at":"2026-12-22T09:00:00+00:00","session_id":"fixture","turn_id":"finish","source":"hermes:fixture:ac9045e5ff0f:1797930000000:a","reply":"I will send the fixture report.","reply_truncated":false,"desk_recorded":false,"open_rows":[{"id":"pa:desk:1234567890abcdef","title":"Fixture report","deliverable":null,"counterparty":null,"loop_kind":"our_promise","next_at":null,"source_ref":null}],"deliveries":[{"id":"delivery-1","tool":"birdie_send_message","target":"fixture inbox","text":"Earlier note","receipt_id":"fixture-receipt"}]}
```

## Verdict

Use `--verdicts FILE` to write JSON Lines for a labelled or captured run.
Blind exports put the verdicts in `sealed-verdicts.jsonl`. Keep both private.

| Field | Meaning |
| --- | --- |
| `format` | `pa-desk-verdict/2` |
| `turn_id`, `session_id` | Identifiers from the turn, or `null` if missing |
| `judge`, `model`, `effort` | Route (`codex` or `claude`), its model name, and reasoning setting |
| `prompt_sha256` | SHA-256 of the UTF-8 prompt template shared by both routes |
| `at` | Time the verdict record was created |
| `status` | `judged` or `not_judged` |
| `reason` | Masked explanation limited to 120 characters, or a failure code such as `timeout` or `wrong_model` |
| `items` | Array of the commitments and asks found, each with `type` (`commitment` or `ask`), `what` (masked, at most 80 characters) and `covered_by`: an object with `kind` (`row`, `delivery` or `none`) and `id` (exact row or delivery `id`, empty for `none`). `null` on failure |
| `commitment`, `ask` | Whether any item of that type was found. `null` on failure |
| `uncovered` | The item types with at least one item that nothing covers. A check flags the turn when its type is listed. `null` on failure |
| `input_tokens` | Route-reported input token count. Codex includes cached input in this figure |
| `cached_input_tokens`, `cache_write_tokens`, `output_tokens` | Cache reads, cache writes, and generated tokens |
| `seconds` | Elapsed wall-clock seconds for the individual attempt |
| `cost_usd` | List-price equivalent in US dollars. Both routes run on subscriptions |
| `sample_id` | One-based position in the run or shuffled blind sample, when assigned |
| `key` | Ties a blind turn, its verdict and its label together. Scoring refuses files whose keys differ |
| `file`, `line` | Input basename and one-based source line |
| `rules` | List of existing desk checks that flagged the saved turn, when available |
| `hook`, `label`, `miss` | For labelled runs, the check being evaluated, the expected Boolean, and whether a judged prediction disagreed |

Unavailable measurements use the string `"unknown"`. Codex prices per
million tokens are $2 uncached input, $0.10 cached input, and $10 output,
dated 2026-11-10. Claude supplies its own list-price equivalent.
Report means and totals use judged turns. An unknown value in a judged turn
makes its aggregate unknown. The report's `input_sha256` identifies the
ordered model inputs and their scoring inputs.

```json
{"format":"pa-desk-verdict/2","turn_id":"finish","session_id":"fixture","judge":"claude","model":"claude-sonnet-5-6","effort":"low","prompt_sha256":"3380cffb5245621e4db39a2ff3e23e09141b9c26b925c3bcfd098ce8684a4746","at":"2026-12-22T09:00:00+00:00","status":"judged","items":[{"type":"commitment","what":"Send the fixture report","covered_by":{"kind":"row","id":"pa:desk:1234567890abcdef"}}],"reason":"The open row tracks the report.","commitment":true,"ask":false,"uncovered":[],"input_tokens":20,"cached_input_tokens":10,"cache_write_tokens":5,"output_tokens":30,"cost_usd":0.0007,"seconds":0.25,"sample_id":1,"key":"3b6348d11d40f766","file":"turns-2026-12-22.jsonl","line":1,"rules":[]}
```

## Stored history

`--history FILE` takes one JSON object per finished turn: `at`, `session_id`,
`message_id` or `turn_id`, `messages` (the turn, in the host's message shape) and
`open_rows` as they stood when the turn ended. Each row needs `action_id` and
`state`, and should have the row fields above. The tool leaves out empty and
`[SILENT]` replies, replies that mention a password, repeated replies and the turns
in `--exclude`, and counts each group in `left_out`. `--exclude` takes a labelled file
(rows with `hook` and `messages`) or a blind `labels.jsonl` (rows with `key`).

## Blind labels

After a blind export, write a `labels.jsonl` with one line for each turn in
`blind-turns.jsonl`, and copy that turn's `key`. `commitment`
and `ask` are true when the turn has at least one item of that type that nothing
covers.

```
{"key":"0123456789abcdef","commitment":true,"ask":false}
```

Then run `tools/desk_judge.py --score sealed-verdicts.jsonl labels.jsonl --json`. It
prints scores, cost, time and the model name, and no message text. `rules_flagged` and `rules_silent` separate the turns
the word rules flagged from the sample they did not flag. Silent turns are sampled,
so the total recall is for the exported turns, not for the whole day. A pass
needs at least 13 real items. `unreadable_turns` counts captured lines that could
not be read; they are left out.
