# Can an empty lookup settle a timed-out request?

A worker has already picked up a reservation. The client times out. A fresh lookup finds no receipt. The service then closes the operation to future writes. **Can the client report that the reservation never happened?**

Only if the evidence covers the gap between the read and closure. In the first row the worker commits inside that gap. Closing the operation leaves the receipt intact.

![The same worker can commit between a read and a seal, but cannot commit after a seal.](late-commit.svg)

## Replay the gap

Run from the repository root with Python 3.12. This part uses only the standard library.

```sh
python3.12 -IB late_commit.py --order ARARRBB --strategy read_seal
python3.12 -IB late_commit.py --order ARARRBB --strategy seal_read
```

The first command reports `not_applied` even though SQLite contains `receipt-A`. The second correctly reports `not_applied`. Try `AARRRBB` instead. The reservation wins before recovery starts, so sealing first preserves the original receipt and reports `applied`.

## What counts as a seal?

The simulated service can **seal** one operation. This permanently prevents any worker from committing it, even a worker already holding the job. A seal preserves earlier commits. The worker checks the seal and records the reservation in one SQL statement. A unique ID prevents a second reservation for the same operation in every strategy.

A real service would need to guarantee that behavior. Removing a queue entry alone still leaves work in progress. A read-only recovery client cannot manufacture a seal. If the service supplies neither a matching receipt nor proof of final absence, the client can keep the result `unknown`.

## All 210 orders

A and B are two deliveries of one job. Each worker first tries to claim its copy, then attempts a write. R performs two recovery steps and reports. The seven positions give 35 choices for R, then six for A. B takes the remaining two. A blocked step still occupies its slot.

| Recovery steps | Applied | Absent | Unknown | Missed | Late |
| --- | ---: | ---: | ---: | ---: | ---: |
| Read, guess absence on empty | 36 | 0 | 0 | 126 | 48 |
| Read, keep empty unresolved | 36 | 0 | 174 | 0 | 0 |
| Dequeue then read | 68 | 90 | 0 | 28 | 24 |
| Read then seal | 36 | 114 | 0 | 60 | 0 |
| Seal then read | 36 | 174 | 0 | 0 | 0 |

**Applied** and **Absent** count correct reports. **Missed** means the receipt already existed when the client reported absence. **Late** means it appeared afterward. The two read-only strategies leave their second step idle. Each row covers the same 210 schedules. These counts describe the model and carry no production probabilities.

The [simulator](late_commit.py) finishes both deliveries and reopens the database before judging the report. An [independent check](test_late_commit.py) derives the winning worker and every observed receipt from event positions alone. It compares all 1,050 results individually.

```sh
python3.12 -IB late_commit.py
python3.12 -B -m unittest -v test_late_commit
```

This model assumes fresh reads and one authoritative database. The row itself is the effect. It does not model an external payment, a crash between two services, or a stale replica.

## What the SDK retries

A [separate offline test](test_hosted_timeout.py) counts HTTP requests to `/v1/responses` in OpenAI Agents Python. It uses the real runner and a mock HTTP transport. Every request ends in a read timeout. The runner has one retry for network errors. The underlying OpenAI client has retries disabled.

| Request | 0.28.0 | 0.29.0 | 0.30.0 |
| --- | ---: | ---: | ---: |
| Plain input | 2 | 2 | 2 |
| Hosted MCP tool offered | 1 | 1 | 1 |
| MCP approval forwarded without a tool definition | 1 | 1 | 1 |

The test compares serialized JSON bodies. Only `tools` changes for the offer and only `input` for the synthetic approval. No model or hosted tool runs. The counts measure model requests and say nothing about whether an external action completed. The SQLite schedules above explore that separate question.

After [creating the three environments](README.md#reproduce-the-comparison), run the probe with each one.

```sh
for sdk in 0.28.0 0.29.0 0.30.0; do
  ".venv-$sdk/bin/python" -IB test_hosted_timeout.py -q || exit 1
done
```

## Background

The [two orders proposed in OpenAI Agents #6735](https://github.com/openai/openai-agents-python/issues/6735#issuecomment-7873756198) and [VoiceScapee’s response](https://github.com/openai/openai-agents-python/issues/6735#issuecomment-7874075051) motivated this experiment. [TraceGap §6.3](https://github.com/pushkardg/tracegap/blob/753e96dada8ed3118510b2b0eac2df03e2d74108/proposals/openai-agents-crash-safe-tool-actions.md#L256-L268) describes lookup coverage. The [SDK documentation proposal](https://github.com/openai/openai-agents-python/blob/519505090fbf70d444110d01f8212b45f8823927/docs/models/index.md#L668-L670) discusses retries after hosted MCP requests. The seal is a property of this simulated service.

Independent tests prepared with AI assistance.
