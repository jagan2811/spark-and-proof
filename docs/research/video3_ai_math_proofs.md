# Research dossier: OpenAI's bulk release of mathematical papers (October 2026)

Use only these facts. Where sources disagree, say so or use the wording given. Don't add results, quotes or numbers.

## Sources
- Wikipedia, "OpenAI bulk release of mathematical papers": https://en.wikipedia.org/wiki/OpenAI_bulk_release_of_mathematical_papers
- Quanta Magazine, Kakaes column, 6, 9 and 19 Oct 2026: https://www.quantamagazine.org/updates/transformation/
- Scientific American, "The most exciting claims from OpenAI's heap of new proofs": https://www.scientificamerican.com/article/the-most-exciting-claims-from-openais-heap-of-new-proofs/
- Retraction Watch, 8 Oct 2026: https://retractionwatch.com/2026/10/08/openai-withdraws-preprints-722-manuscripts-unsolved-math-problems/
- Terence Tao, "Math 2.0", 10 Oct 2026: https://terrytao.wordpress.com/2026/10/10/math-2-0/

## Timeline
- 8 Sep 2026: OpenAI claims a Navier-Stokes solution (Wikipedia).
- 11 Sep: "A Severe Misalignment of AI in Mathematics" is signed by 28 Fields Medalists (Wikipedia).
- 21 Sep: OpenAI says an unreleased model resolved more than 100 open problems (Wikipedia).
- 6 Oct, a Tuesday: 722 manuscripts posted to GitHub (Wikipedia, Retraction Watch, Quanta).
- 7 Oct: three manuscripts withdrawn (Retraction Watch).
- 8 Oct: Retraction Watch reports 14 revisions.
- 9 Oct: Quanta, "Cracks appear in OpenAI's wall of proofs".

## Numbers
- 722 papers; 719 remain after withdrawals (Quanta, 9 Oct).
- 372 topics or problems; the New York Times counted 377 (via Wikipedia, Quanta). Sources disagree, so say "more than 370".
- About 4,000 problems attempted, and the model "failed on the vast majority" (Quanta, Wikipedia).
- About three hours per result: Quanta quotes OpenAI as "roughly 3 hours of ChatGPT Pro"; the model was internal, not public.
- Lean: OpenAI first claimed about half had Lean proofs; by 9 Oct Quanta reported OpenAI claiming "some 42% of the papers (and climbing)".
- An OpenAI spokesperson said "roughly 50% of the results were released unconfirmed" (Retraction Watch). This is a different measure from the Lean share.
- Withdrawn papers: a sign error invalidated one argument, and a construction used by two dependent papers (Retraction Watch); Quanta describes "a misplaced minus sign" in algebraic geometry.
- No source gives a verified count after 9 Oct. Whether all the items are truly solved problems is unresolved.

## What Lean is
Lean is an open-source language that mechanically checks proofs (Retraction Watch, Scientific American). A Lean-verified tag shows the code type-checks against a formal statement. It does not show that the formal statement matches the claim in the paper. Johan Commelin (Mathlib Initiative) said this translation "needs human experts to read the Lean code", and said, without firsthand confirmation, that some formalizations appear to prove weaker statements than claimed (Quanta, 9 Oct). Quanta also reports a handful of Lean statements had technical issues that could be easily fixed.

## Results and who assessed them
1. A "quasi-Riemann hypothesis": a zero-free region for Re(s) > 7/8. Hector Pasten, on Siegel zeros: "This is not just progress on Siegel zeros—it settles the question"; on whether it advances Riemann, he said some people claim it does and others say not (Scientific American). Jared Lichtman (Stanford): "the most significant AI-for-math achievement so far, by quite a margin", though "poorly written" (Quanta, 19 Oct). Peter Sarnak would not call it a theorem until humans verify it (Wikipedia).
2. Hilbert's tenth problem over the rationals: Pasten: "Their general strategy is original" (Scientific American). No Lean formalization (Wikipedia).
3. Matrix multiplication exponent 9/4: a Lean formalization was provided (Wikipedia).
4. Sigma-model papers: Roland Bauerschmidt (NYU) said the first "seems very reasonable" and the second is "horrible" (Scientific American).

## Positions
- Critical: Tristan Buckmaster: "I don't think they've done their sort of due diligence at all" (Wikipedia). Andrew Sutherland: claims should be treated as unverified until replicable (Wikipedia). Dana Moshkovitz called one preprint "so horribly written" it can't be read without AI help (Wikipedia). Mihalis Dafermos (Princeton): several papers are too vague to be proofs (Quanta). Alex Townsend (Cornell): OpenAI should have announced the Lean-verified papers first (Retraction Watch).
- Terence Tao contrasts "Math 1.0" and "Math 2.0" and says solutions are being "harvested at large scale in an unsustainable fashion" (his blog; Quanta, 6 Oct).
- Supportive or cautious: Jeremy Avigad: "It's clear that the OpenAI release includes major advances" (Quanta). Melanie Wood: "the beginning, not the completion" of human understanding (Wikipedia). Levent Alpöge: "obviously the most significant moment in mathematical history" (Wikipedia). Daniel Litt called the papers "research findings" or "raw data" (Quanta).

## Don't use
- Any "solved the Riemann hypothesis" claim: it is not that.
- Navier-Stokes as settled: the sources don't establish verification.
- Claims from personal disputes over credit.

## The withdrawals in detail (added after re-reading Retraction Watch, Scientific American)
- One sign error "invalidated an argument in one manuscript and the construction used by two dependent papers" (Retraction Watch). So a single error brought down all three. This corrects the wording under Numbers above.
- The three papers: on Weil classes of abelian eightfolds, Kuga-Satake correspondences for K3 surfaces, and the rational Hodge conjecture for products of K3 surfaces (Retraction Watch). All in algebraic geometry (Quanta).
- Withdrawn in "less than 24 hours" (Retraction Watch). Dan Roberts, an OpenAI research lead, announced it on X. 14 other manuscripts were revised.
- Who found it is reported differently: an OpenAI spokesperson said the errors were identified "during an audit" (Retraction Watch); Scientific American says "outside scientists found mistakes", unnamed. No source names a person. Don't invent one.
- OpenAI's spokesperson: "We welcome scrutiny and feedback from the mathematical community." Andrew Sutherland (MIT) called the quick action "the responsible thing to do" (Retraction Watch).
- The Lean technical issues were raised on a Lean Zulip thread (Quanta, 9 Oct).

## Added 8 Nov 2026 from OpenAI's release notes and later Quanta coverage
- The 14 revisions: OpenAI's history page, 7 Oct 2026: "We have revised 14 other manuscripts with proof repairs, corrected statements, clearer hypotheses and dependencies, and one correction to an obsolete citation." 13 more were updated only to cite revised companions. https://github.com/openai/math/blob/main/history.md
- The sign error "invalidates a stabilization-trace cancellation argument" in "Algebraicity of Weil classes on split abelian eightfolds" (same page). No source names who found it.
- 42%: OpenAI's history page, 7 Oct: "300 / 719 = ~42%" of top-line results formalized. The earlier "about half" (Quanta, 6 Oct) counted results differently; no source explains the difference. The README says 721 manuscripts in 373 families; the press used 722 and 372.
- "Roughly 50% released unconfirmed": an OpenAI spokesperson told Retraction Watch that the Advisory Group on Mathematics and AI (nine members, hosted at the Institute for Advanced Study, per Wikipedia) recommended releasing the results without waiting for "full formalization". No source defines "unconfirmed" further.
- Replication: the model is unreleased; Quanta (6 Oct) says OpenAI "intends to release" it "once they deem it safe". The README gives abridged reasoning summaries for ten result families and no prompts.
- Quasi-Riemann: Quanta, 19 Oct 2026, says the 7/8 version dated 30 Sep "was formally verified using the Lean programming language"; a 5 Oct 11/12 version "is not yet formally verified". https://www.quantamagazine.org/ai-proved-the-quasi-riemann-hypothesis-what-happens-now-20261019/
- After 9 Oct no source gives a new count of verified, withdrawn or revised results (OpenAI added two manuscripts on 26 Oct).
