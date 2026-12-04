# Release notes for the platform owner

Things to know when you upgrade. The newest release comes first.

## Claims review for developer projects

### Providers that are not Claude need a fresh accuracy check

The letter reading now also picks up the claimed days and activity codes from a contractor's claim. The prompts changed, so the prompt version is now **2**: accuracy passes recorded on version 1 no longer count.

- **Who is affected:** a company whose questions, register or letter reading is routed to a provider that is not Claude.
- **What happens:** the AI console shows that provider as needing a check, and the routing cannot be saved to it until it passes.
- **What to do:** in the AI console, run the accuracy check again for that provider (Providers tab), then save the routing. Claude needs no check.

## Tender Agent (first release with the Agent)

### The Agent's routing starts as a copy of "Reading documents"

The upgrade adds three AI jobs: **Agent — reasoning** (`agent`), **Agent — quick steps**
(`agent_fast`) and **Agent — second opinion** (`agent_review`). Each one starts with the same
providers as **Reading documents**.

The reasoning job calls tools. A provider that is not Claude may do it only after it has passed the **tools check**.

- **When Reading documents uses a provider that is not Claude**, and that provider has not passed the tools check, the AI console refuses to save the routing. It shows "Needs a tools check" on the Agent — reasoning row.
- **What to do:** in the AI console, either:
  - set Agent — reasoning to Claude; or
  - run the tools check for that provider on the Providers tab, then save.
- **The other two Agent jobs** (quick steps and second opinion) call no tools, so they need no tools check.

### The tools check is not counted in the monthly spend cap

The tools check (Providers tab, "Run tools check") makes a few small model calls. They are not recorded in AI usage, so the monthly cap does not count them. In the code, this is `app/ai/tools_check.py` and `app/platform/ai_tools_check_api.py`.

- **Who can run it:** only you, the platform owner, and only after you confirm the estimated cost on screen.
- **How long it takes:** up to 120 seconds; after that it stops, saves nothing and says the provider did not answer in time. While it runs, the same server process will not start a second check of the same provider.
- **How much it costs:** a few cents per run, at the provider's own prices.

### Calls that time out are now counted

Sometimes a model call times out or is cut off before the provider reports its token use. Such a call is now recorded with an estimate of what was sent and received, not as zero tokens. The estimate errs high, so the monthly cap may stop a little early, never late. The estimate counts:

- every character of the request at 3 characters a token;
- 1,600 tokens for each PDF page sent;
- the answer text received before the cut, at the same rate.

These rows show the outcome "error".
