# Tender analysis: competitor scan (Saudi Arabia/GCC, owner side)

Date: 2026-11-30. This is a desk scan of vendors' sites and trade press; nothing was tested hands-on. "?" means a feature could not be confirmed, not that the product lacks it.

## Comparison

Key: Y = confirmed, P = partial, N = not found, ? = not verified.

| Product | Bid levelling | Benchmark / history | AI document review | Unbalanced bids | Arabic | Owner focus | Bidder portal / sealed bids |
|---|---|---|---|---|---|---|---|
| Autodesk BuildingConnected Pro | Y | N | N | N | N | P | Y / ? |
| Procore Bidding + Bid Leveling Agent | Y (AI) | N | Y | P (outliers) | ? | P | Y / ? |
| Oracle Aconex Tenders | P | N | N | N | N (dropped) | Y | Y / ? |
| RIB CostX | Y | P (rate libraries) | N | N | ? | N | P / N |
| Causeway | Y | P | N | N | ? | P | Y / ? |
| Bluebeam Max (2026) | N | N | Y (drawings) | N | ? | N | N |
| Aitenders / Document Crunch | N | N | Y | N | ? / N | N | N |
| Etimad (Saudi government) | P | N | N | N | Y | Y (government) | Y / Y |
| ProTenders (UAE, entering KSA) | Y | P | P (beta) | ? | N | Y | Y / Y |
| TruBuild (Saudi, seed 2025) | Y | Y | Y | ? | ? | Y | ? |
| Arctis AI (Germany) | Y | Y | Y | N | N (EN/DE) | Y | ? |
| Tenderhub | Y | N | Y | Y | N | ? | ? |
| SAP Ariba / Coupa | Y (generic) | P | Y | P | ? | Y (generic) | Y / Y |

### Notes on individual products

- **ProTenders** publishes prices per project: $1,250, $2,200 or $3,625 a month for 5 projects, billed in AED or SAR.
- **Procore** charges a yearly fee based on construction volume.
- **Nomic** charges $20 to $40 per user a month.
- **Trimble** agreed on 2026-04-02 to buy **Document Crunch**.
- **Oracle Aconex** lists Arabic as no longer supported.

## Where we are different

1. **Arabic and English together.** BoQ headers in both languages and a bilingual recommendation. No competitor's Arabic support was confirmed.
2. **A pre-issue check of the developer's own package.** It reads FIDIC with Saudi amendments, the specs and the BoQ against each other. Other tools review for contractors or review drawings.
3. **Rule-based arithmetic you can audit, with AI only for the words.** That covers corrected totals, outliers against the median, and unbalanced-bid detection; only Tenderhub claims the last.
4. **One owner-side package with Saudi context:** benchmarks from your own history plus uploaded price books, unbalanced bids, and deviations. The closest are TruBuild and Arctis.

## Where competitors are ahead

- Bidder invitations and a portal (BuildingConnected, Procore, Aconex, ProTenders).
- **Sealed, time-stamped bids with technical and commercial envelopes** (ProTenders, Etimad). Saudi buyers expect this.
- Importing PDFs, scans and GAEB files, not just Excel (Arctis, Nerco).
- Filling missing rates ("plugging") with an audit trail (BuildingConnected, Causeway, BidLevel).
- Prequalification and risk data (TradeTapp); award letters and scenarios (ProTenders, Ariba/Coupa); quantity takeoff (CostX, Kreo, Togal).

## Recommendations

1. A minimal sealed submission: an upload link per bidder, a deadline lock, receipts with time stamps, and the technical envelope opened before the commercial one.
2. Plug missing rates from the median or the benchmark, with every change logged and reversible, and show a normalised total.
3. Lead with the pre-issue check and the Arabic BoQ.
4. Import priced BoQs from PDFs and scans using Claude.
5. Make unbalanced-bid detection show whether the ranking would change.

Defer takeoff and prequalification.

## Competitors to watch

- **ProTenders:** the workflow, and the price anchor.
- **TruBuild:** Saudi, AI, owner side.
- **Arctis AI:** the closest in features, but no Arabic and no GCC presence.

The full source URLs are in the research transcript of this session.
