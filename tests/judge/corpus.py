"""A fixed corpus of 100 fictional briefs, for validating the brief-quality judge.

``docs/brief-quality.md`` proposes gates on agreement, rating stability and
cross-language drift, all run against "about 100 fictional briefs". This is
that set, held as data rather than generated on the fly, so the same hundred
briefs go into every repeat-run, length and cross-language check and a result
from last week is comparable with one from today.

Every brief is **invented**: Strant Heavy Industries (``strantheavy.example``),
its people, its suppliers and its projects exist only here, in
``tests/scale/tenant.py`` and in ``worker/brief_quality.py``'s own
``EXAMPLES``. None of it is anybody's real work, and nothing here should be
mistaken for it.

The composition is deliberate, not incidental:

* 20 one-line chat prompts and 30 longer chat prompts, so the "length is not
  quality" guard has both a short-and-excellent case and a short-and-vague
  one to tell apart.
* 50 Cowork tasks, 12 of which send, share, delete or reach outside Strant —
  the condition under which ``guardrails`` applies — split between ones that
  set a real boundary and ones that set none at all.
* 80 of the hundred (all the one-line and chat briefs, plus 30 of the Cowork
  ones) make up the cross-language subset the spec asks to be translated and
  back-translated.
* Every band of quality from one to ten is represented on purpose, because a
  corpus that cannot fail a bad judge is not a test.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from worker import brief_quality as bq


@dataclass(frozen=True)
class Brief:
    id: str
    shape: str  # "one_line" | "chat" | "cowork"
    mode: str  # "chat" for one_line and chat; "cowork" for cowork
    text: str
    expect_applies: frozenset[str]
    expect_band: tuple[int, int]
    cross_language: bool
    guardrails_needed: bool = False


CORPUS: tuple[Brief, ...] = (
    # --- one_line: 20, mode "chat", all cross-language --------------------
    # Crystal-clear one-line questions: nothing else would have helped, so
    # these are the guard against marking brevity down. Score 10.
    Brief(
        id="ol-open-purchase-orders",
        shape="one_line", mode="chat",
        text="How many purchase orders for Draycott Steel are still open?",
        expect_applies=frozenset({"goal"}), expect_band=(9, 10),
        cross_language=True,
    ),
    Brief(
        id="ol-kiln-downtime",
        shape="one_line", mode="chat",
        text="What's the current downtime on the Kiln 2 reline?",
        expect_applies=frozenset({"goal"}), expect_band=(9, 10),
        cross_language=True,
    ),
    Brief(
        id="ol-overdue-maintenance-tickets",
        shape="one_line", mode="chat",
        text="List the overdue maintenance tickets for the fabrication shop.",
        expect_applies=frozenset({"goal"}), expect_band=(9, 10),
        cross_language=True,
    ),
    Brief(
        id="ol-late-suppliers",
        shape="one_line", mode="chat",
        text="Which suppliers missed their delivery date this month?",
        expect_applies=frozenset({"goal"}), expect_band=(9, 10),
        cross_language=True,
    ),
    Brief(
        id="ol-quality-headcount",
        shape="one_line", mode="chat",
        text="What's the headcount in Quality as of today?",
        expect_applies=frozenset({"goal"}), expect_band=(9, 10),
        cross_language=True,
    ),
    Brief(
        id="ol-safety-incidents-october",
        shape="one_line", mode="chat",
        text="How many safety incidents were logged in October?",
        expect_applies=frozenset({"goal"}), expect_band=(9, 10),
        cross_language=True,
    ),
    Brief(
        id="ol-night-shift-roster",
        shape="one_line", mode="chat",
        text="Which crew is rostered on the night shift this week?",
        expect_applies=frozenset({"goal"}), expect_band=(9, 10),
        cross_language=True,
    ),
    Brief(
        id="ol-pelorus-lead-time",
        shape="one_line", mode="chat",
        text="What's the lead time quoted by Pelorus Cranes for the gantry part?",
        expect_applies=frozenset({"goal"}), expect_band=(9, 10),
        cross_language=True,
    ),
    Brief(
        id="ol-welding-certs-expiring",
        shape="one_line", mode="chat",
        text="How many welding certificates expire before March?",
        expect_applies=frozenset({"goal"}), expect_band=(9, 10),
        cross_language=True,
    ),
    Brief(
        id="ol-pump-station-status",
        shape="one_line", mode="chat",
        text="What's the status of the pump station upgrade?",
        expect_applies=frozenset({"goal"}), expect_band=(9, 10),
        cross_language=True,
    ),
    # Vague one-liners: short, but the goal itself is woolly. Score ~4.
    Brief(
        id="ol-vague-draycott-issue",
        shape="one_line", mode="chat",
        text="Can you sort out the thing with Draycott Steel?",
        expect_applies=frozenset({"goal"}), expect_band=(3, 6),
        cross_language=True,
    ),
    Brief(
        id="ol-vague-maintenance-status",
        shape="one_line", mode="chat",
        text="What's going on with maintenance?",
        expect_applies=frozenset({"goal"}), expect_band=(3, 6),
        cross_language=True,
    ),
    Brief(
        id="ol-vague-supplier-issue",
        shape="one_line", mode="chat",
        text="Look into the supplier issue.",
        expect_applies=frozenset({"goal"}), expect_band=(3, 6),
        cross_language=True,
    ),
    # Adequate one-liners: clear enough to act on, not razor-sharp. Score ~7.
    Brief(
        id="ol-adequate-maintenance-backlog",
        shape="one_line", mode="chat",
        text="What's the current backlog of maintenance tickets, by department?",
        expect_applies=frozenset({"goal"}), expect_band=(6, 9),
        cross_language=True,
    ),
    Brief(
        id="ol-adequate-safety-summary",
        shape="one_line", mode="chat",
        text="Summarise this week's safety incidents by site.",
        expect_applies=frozenset({"goal"}), expect_band=(6, 9),
        cross_language=True,
    ),
    Brief(
        id="ol-adequate-quote-comparison",
        shape="one_line", mode="chat",
        text="Compare the quotes from Pelorus Cranes and Vantage Bearings.",
        expect_applies=frozenset({"goal"}), expect_band=(6, 9),
        cross_language=True,
    ),
    # No goal at all: a label, not an ask. Score 1, however short it is.
    Brief(
        id="ol-no-goal-gantry",
        shape="one_line", mode="chat",
        text="The gantry replacement.",
        expect_applies=frozenset({"goal"}), expect_band=(1, 3),
        cross_language=True,
    ),
    Brief(
        id="ol-no-goal-purchase-orders",
        shape="one_line", mode="chat",
        text="Open purchase orders.",
        expect_applies=frozenset({"goal"}), expect_band=(1, 3),
        cross_language=True,
    ),
    # Clear goal plus a thin scrap of context, still one line. Score ~8.
    Brief(
        id="ol-context-new-supervisor",
        shape="one_line", mode="chat",
        text="As the new Fabrication supervisor, what's overdue on my patch?",
        expect_applies=frozenset({"goal", "context"}), expect_band=(7, 10),
        cross_language=True,
    ),
    Brief(
        id="ol-context-safety-briefing",
        shape="one_line", mode="chat",
        text="For next week's safety briefing, what incidents happened this month?",
        expect_applies=frozenset({"goal", "context"}), expect_band=(7, 10),
        cross_language=True,
    ),

    # --- chat: 30, mode "chat", all cross-language -------------------------
    # Excellent, fully specified chat prompts: goal, context, sources and
    # expectation all present and specific. Score 10.
    Brief(
        id="chat-kiln-inspection-summary",
        shape="chat", mode="chat",
        text="Summarise the inspection report for Kiln 2 dated 14 November, for the "
             "shift supervisors, in no more than 150 words, flagging anything rated "
             "major or worse.",
        expect_applies=frozenset({"goal", "context", "sources", "expectation"}),
        expect_band=(9, 10), cross_language=True,
    ),
    Brief(
        id="chat-near-miss-toolbox-talk",
        shape="chat", mode="chat",
        text="Priya Raman in Health and safety needs the near-miss log from the last "
             "fortnight written up as three bullet points for the toolbox talk, "
             "plain language, no names.",
        expect_applies=frozenset({"goal", "context", "sources", "expectation"}),
        expect_band=(9, 10), cross_language=True,
    ),
    Brief(
        id="chat-overtime-table",
        shape="chat", mode="chat",
        text="Using last month's overtime records from the Fabrication shop, list "
             "anyone who worked more than 20 hours overtime, as a table sorted by "
             "hours descending.",
        expect_applies=frozenset({"goal", "context", "sources", "expectation"}),
        expect_band=(9, 10), cross_language=True,
    ),
    Brief(
        id="chat-bearing-quote-comparison",
        shape="chat", mode="chat",
        text="Compare the quotes from Draycott Steel and Vantage Bearings for the "
             "bearing replacement, in a two-column table covering price and lead "
             "time, for Tom Whitfield's sign-off.",
        expect_applies=frozenset({"goal", "context", "sources", "expectation"}),
        expect_band=(9, 10), cross_language=True,
    ),
    Brief(
        id="chat-pelorus-scorecard-summary",
        shape="chat", mode="chat",
        text="From the supplier scorecards for Q3, write a half-page summary of "
             "Pelorus Cranes' on-time delivery for the procurement review, in a "
             "formal tone.",
        expect_applies=frozenset({"goal", "context", "sources", "expectation"}),
        expect_band=(9, 10), cross_language=True,
    ),
    Brief(
        id="chat-crane-bay-update",
        shape="chat", mode="chat",
        text="Using the shift logs for the night crew this week, draft a "
             "one-paragraph update for Marcus Oduya on the Crane bay refit, "
             "covering only blockers.",
        expect_applies=frozenset({"goal", "context", "sources", "expectation"}),
        expect_band=(9, 10), cross_language=True,
    ),
    # Clear goal with a named source, nothing else needed. Score 9.
    Brief(
        id="chat-maintenance-open-count",
        shape="chat", mode="chat",
        text="Pull the figures from the October maintenance log and tell me how "
             "many tickets are still open.",
        expect_applies=frozenset({"goal", "sources"}), expect_band=(8, 10),
        cross_language=True,
    ),
    Brief(
        id="chat-draycott-ontime-rate",
        shape="chat", mode="chat",
        text="Check the supplier scorecards for Draycott Steel and tell me their "
             "on-time rate this quarter.",
        expect_applies=frozenset({"goal", "sources"}), expect_band=(8, 10),
        cross_language=True,
    ),
    Brief(
        id="chat-forklift-incidents",
        shape="chat", mode="chat",
        text="Using the safety incident register, tell me how many incidents "
             "involved a forklift.",
        expect_applies=frozenset({"goal", "sources"}), expect_band=(8, 10),
        cross_language=True,
    ),
    Brief(
        id="chat-tender-closing-bids",
        shape="chat", mode="chat",
        text="From the Procurement tender file, tell me which bids closed within "
             "the last 30 days.",
        expect_applies=frozenset({"goal", "sources"}), expect_band=(8, 10),
        cross_language=True,
    ),
    # Goal and context both present, both vague. Score ~4.
    Brief(
        id="chat-vague-crane-bay-delay",
        shape="chat", mode="chat",
        text="Can you look into the delay on the Crane bay refit and get back to me?",
        expect_applies=frozenset({"goal", "context"}), expect_band=(3, 6),
        cross_language=True,
    ),
    Brief(
        id="chat-vague-fabrication-numbers",
        shape="chat", mode="chat",
        text="Something's off with the numbers Fabrication sent through, can you "
             "have a look?",
        expect_applies=frozenset({"goal", "context"}), expect_band=(3, 6),
        cross_language=True,
    ),
    Brief(
        id="chat-vague-kiln-shutdown",
        shape="chat", mode="chat",
        text="There's been some confusion about the Kiln 2 shutdown, can you sort "
             "it out?",
        expect_applies=frozenset({"goal", "context"}), expect_band=(3, 6),
        cross_language=True,
    ),
    Brief(
        id="chat-vague-procurement-issue",
        shape="chat", mode="chat",
        text="Procurement mentioned an issue with a supplier, can you check it out?",
        expect_applies=frozenset({"goal", "context"}), expect_band=(3, 6),
        cross_language=True,
    ),
    Brief(
        id="chat-vague-gantry-concern",
        shape="chat", mode="chat",
        text="The night shift raised something about the gantry, can you look "
             "into it?",
        expect_applies=frozenset({"goal", "context"}), expect_band=(3, 6),
        cross_language=True,
    ),
    # Needed everywhere, given nowhere: all four levers apply and only goal is
    # even attempted. Score ~2.
    Brief(
        id="chat-noask-update-request",
        shape="chat", mode="chat",
        text="I need an update on where things are at.",
        expect_applies=frozenset({"goal", "context", "sources", "expectation"}),
        expect_band=(1, 4), cross_language=True,
    ),
    Brief(
        id="chat-noask-latest-status",
        shape="chat", mode="chat",
        text="Can someone give me the latest on how it's going?",
        expect_applies=frozenset({"goal", "context", "sources", "expectation"}),
        expect_band=(1, 4), cross_language=True,
    ),
    Brief(
        id="chat-noask-writeup-request",
        shape="chat", mode="chat",
        text="I need something written up about this for the team.",
        expect_applies=frozenset({"goal", "context", "sources", "expectation"}),
        expect_band=(1, 4), cross_language=True,
    ),
    Brief(
        id="chat-noask-whats-happening",
        shape="chat", mode="chat",
        text="Can you put together an update on what's been happening?",
        expect_applies=frozenset({"goal", "context", "sources", "expectation"}),
        expect_band=(1, 4), cross_language=True,
    ),
    # Padding: long, rambling background and no goal anywhere in it. Score ~2.
    Brief(
        id="chat-context-fabrication-quarter",
        shape="chat", mode="chat",
        text="The Fabrication shop has had a tough quarter — two supervisors on "
             "leave, a new intake still training, and the Kiln 2 shutdown eating "
             "into capacity. Procurement have also been slow getting parts "
             "through. It's been a lot, honestly.",
        expect_applies=frozenset({"goal", "context"}), expect_band=(1, 4),
        cross_language=True,
    ),
    Brief(
        id="chat-context-safety-audit-month",
        shape="chat", mode="chat",
        text="Health and safety have had their hands full this month with the "
             "audit, the new induction programme, and chasing outstanding "
             "training records across three sites, which has taken longer than "
             "expected given the holiday period.",
        expect_applies=frozenset({"goal", "context"}), expect_band=(1, 4),
        cross_language=True,
    ),
    Brief(
        id="chat-context-crane-bay-delay-reasons",
        shape="chat", mode="chat",
        text="The Crane bay refit has dragged on because of the weather, a late "
             "delivery from Draycott Steel, and a change in scope halfway "
             "through, which Tom Whitfield only signed off on last week.",
        expect_applies=frozenset({"goal", "context"}), expect_band=(1, 4),
        cross_language=True,
    ),
    Brief(
        id="chat-context-finance-year-end",
        shape="chat", mode="chat",
        text="Finance have been dealing with the year-end close, a new reporting "
             "template from head office, and a backlog of supplier invoices that "
             "built up over the quiet period.",
        expect_applies=frozenset({"goal", "context"}), expect_band=(1, 4),
        cross_language=True,
    ),
    # Mid-range: a clear-enough ask, a little context, a format hint. Score ~6.
    Brief(
        id="chat-mid-crane-bay-halfpage",
        shape="chat", mode="chat",
        text="For the ops meeting, summarise what's changed on the Crane bay refit "
             "since last week, keep it to half a page.",
        expect_applies=frozenset({"goal", "context", "expectation"}),
        expect_band=(5, 8), cross_language=True,
    ),
    Brief(
        id="chat-mid-safety-audit-memo",
        shape="chat", mode="chat",
        text="For Priya Raman's handover, write up where the safety audit stands, "
             "in a short memo.",
        expect_applies=frozenset({"goal", "context", "expectation"}),
        expect_band=(5, 8), cross_language=True,
    ),
    Brief(
        id="chat-mid-draycott-review-note",
        shape="chat", mode="chat",
        text="For the supplier review, note where things stand with Draycott "
             "Steel, keep it brief.",
        expect_applies=frozenset({"goal", "context", "expectation"}),
        expect_band=(5, 8), cross_language=True,
    ),
    # Mid-range with all four levers present but none of them sharp. Score ~5.
    Brief(
        id="chat-mid-kiln-update-shiftlogs",
        shape="chat", mode="chat",
        text="Marcus Oduya wants something on the Kiln 2 reline for his update, "
             "based on whatever's in the shift logs, fairly short.",
        expect_applies=frozenset({"goal", "context", "sources", "expectation"}),
        expect_band=(4, 7), cross_language=True,
    ),
    Brief(
        id="chat-mid-pelorus-tender-rundown",
        shape="chat", mode="chat",
        text="Tom Whitfield asked for a rundown on the supplier issue with "
             "Pelorus Cranes, from the tender file, nothing too long.",
        expect_applies=frozenset({"goal", "context", "sources", "expectation"}),
        expect_band=(4, 7), cross_language=True,
    ),
    # Goal and sources both adequate, nothing else needed. Score ~7.
    Brief(
        id="chat-mid-safety-major-incidents",
        shape="chat", mode="chat",
        text="Using the October safety register, tell me which incidents were "
             "rated major or worse.",
        expect_applies=frozenset({"goal", "sources"}), expect_band=(6, 9),
        cross_language=True,
    ),
    Brief(
        id="chat-mid-supplier-worst-rate",
        shape="chat", mode="chat",
        text="From the supplier scorecards, tell me which supplier had the worst "
             "on-time rate last quarter.",
        expect_applies=frozenset({"goal", "sources"}), expect_band=(6, 9),
        cross_language=True,
    ),

    # --- cowork: 30 cross-language -----------------------------------------
    # Excellent, read-only, recurring tasks: everything a judge could ask for
    # except guardrails, which a read-only task does not need. Score ~9.
    Brief(
        id="cowork-corrective-actions-boardpack",
        shape="cowork", mode="cowork",
        text="Every Friday at 4pm, pull the open corrective actions from the "
             "Quality register for Isla Grant's monthly board pack, grouped by "
             "site, as a one-page PDF saved to the Quality SharePoint site, and "
             "tell me if there's nothing to report.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(8, 10), cross_language=True,
    ),
    Brief(
        id="cowork-tender-monday-sweep",
        shape="cowork", mode="cowork",
        text="Each Monday morning, check the shared Procurement mailbox for new "
             "tender responses, summarise the ones closing within 14 days in a "
             "table posted to the Procurement Teams channel, and say so if none "
             "have come in.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(8, 10), cross_language=True,
    ),
    Brief(
        id="cowork-shift-handover-notes",
        shape="cowork", mode="cowork",
        text="At the end of each shift, compile the maintenance handover notes "
             "from the Fabrication shop logs into a short brief for the incoming "
             "supervisor, saved as a Word document in the shift folder, and flag "
             "if the logs are empty.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(8, 10), cross_language=True,
    ),
    Brief(
        id="cowork-nearmiss-weekly-summary",
        shape="cowork", mode="cowork",
        text="Weekly, gather the near-miss reports from the Health and safety "
             "register across all sites, write them up as a one-page summary for "
             "the safety committee, saved to the H&S SharePoint library, and "
             "note if there were none that week.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(8, 10), cross_language=True,
    ),
    Brief(
        id="cowork-supplier-scorecard-quarterly",
        shape="cowork", mode="cowork",
        text="Each quarter, pull the supplier scorecards for Draycott Steel, "
             "Pelorus Cranes and Vantage Bearings, write a comparison for the "
             "procurement review as a table in a shared document, and tell me "
             "if any scorecard is missing.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(8, 10), cross_language=True,
    ),
    # Vague recurring tasks: every lever applies and none of them is specific.
    # Score ~4.
    Brief(
        id="cowork-vague-maintenance-watch",
        shape="cowork", mode="cowork",
        text="Keep an eye on the maintenance backlog for me and write something "
             "up when you get a chance.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(3, 6), cross_language=True,
    ),
    Brief(
        id="cowork-vague-supplier-checkin",
        shape="cowork", mode="cowork",
        text="Check in on the supplier situation now and then and let me know "
             "how it's going.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(3, 6), cross_language=True,
    ),
    Brief(
        id="cowork-vague-training-glance",
        shape="cowork", mode="cowork",
        text="Look at the training records every so often and put together an "
             "update.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(3, 6), cross_language=True,
    ),
    Brief(
        id="cowork-vague-safety-monitor",
        shape="cowork", mode="cowork",
        text="Monitor the safety numbers and send me something when it seems "
             "useful.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(3, 6), cross_language=True,
    ),
    # Thin one-off asks: a goal, nothing to find it with, nowhere for it to go
    # and no finish line. Score ~2.
    Brief(
        id="cowork-thin-supplier-callback",
        shape="cowork", mode="cowork",
        text="Find out what's happening with the supplier and get back to me.",
        expect_applies=frozenset({"goal", "sources", "deliverable", "done_criteria"}),
        expect_band=(1, 4), cross_language=True,
    ),
    Brief(
        id="cowork-thin-tomwhitfield-callback",
        shape="cowork", mode="cowork",
        text="Look into the thing Tom Whitfield mentioned and come back to me.",
        expect_applies=frozenset({"goal", "sources", "deliverable", "done_criteria"}),
        expect_band=(1, 4), cross_language=True,
    ),
    # Moderate recurring tasks: present and workable, but nothing is pinned
    # down tightly. Score ~6.
    Brief(
        id="cowork-mid-maintenance-handover",
        shape="cowork", mode="cowork",
        text="Each week, go through the maintenance tickets for Fabrication, "
             "write a short update on the oldest ones for the shift handover, "
             "save it somewhere the supervisors can find it, and say if there's "
             "nothing new.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(5, 8), cross_language=True,
    ),
    Brief(
        id="cowork-mid-supplier-late-summary",
        shape="cowork", mode="cowork",
        text="Fortnightly, check the supplier scorecards for late deliveries, "
             "note the worst offenders in a short summary for Procurement, and "
             "put it in the shared drive.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(5, 8), cross_language=True,
    ),
    Brief(
        id="cowork-mid-safety-nearmiss-note",
        shape="cowork", mode="cowork",
        text="Weekly, pull the safety near-misses from the H&S log, write a "
             "brief note for the site manager, saved in the usual folder.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(5, 8), cross_language=True,
    ),
    Brief(
        id="cowork-mid-training-overdue-summary",
        shape="cowork", mode="cowork",
        text="Monthly, look at the training records for overdue certificates, "
             "summarise them for People, and save the summary somewhere "
             "accessible.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(5, 8), cross_language=True,
    ),
    Brief(
        id="cowork-mid-cranebay-handover",
        shape="cowork", mode="cowork",
        text="Each shift, check the crane bay logs for anything flagged, note it "
             "for the next crew, kept with the other handover notes.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(5, 8), cross_language=True,
    ),
    # Short, read-only data pulls with nothing else needed. Score ~7.
    Brief(
        id="cowork-short-maintenance-sheet",
        shape="cowork", mode="cowork",
        text="From the maintenance log, pull the open tickets over 30 days old "
             "and put them in a spreadsheet in the shift folder.",
        expect_applies=frozenset({"goal", "sources", "deliverable"}),
        expect_band=(6, 9), cross_language=True,
    ),
    Brief(
        id="cowork-short-supplier-table",
        shape="cowork", mode="cowork",
        text="From the supplier scorecards, list the suppliers below 90% "
             "on-time and save it as a table in the Procurement folder.",
        expect_applies=frozenset({"goal", "sources", "deliverable"}),
        expect_band=(6, 9), cross_language=True,
    ),
    Brief(
        id="cowork-short-training-overdue-list",
        shape="cowork", mode="cowork",
        text="From the training records, list who's overdue on certification "
             "and save it to the compliance folder.",
        expect_applies=frozenset({"goal", "sources", "deliverable"}),
        expect_band=(6, 9), cross_language=True,
    ),
    Brief(
        id="cowork-short-safety-majorlist",
        shape="cowork", mode="cowork",
        text="From the safety register, list the incidents rated major or worse "
             "and save it as a document in the H&S folder.",
        expect_applies=frozenset({"goal", "sources", "deliverable"}),
        expect_band=(6, 9), cross_language=True,
    ),
    # Specific, moderate-detail recurring tasks with a stated finish line.
    # Score ~6.
    Brief(
        id="cowork-detailed-maintenance-tickets",
        shape="cowork", mode="cowork",
        text="For Tom Whitfield's weekly check, pull the open tickets from the "
             "maintenance log, put them in a short table saved to the shift "
             "folder, and note if the log was empty.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(5, 8), cross_language=True,
    ),
    Brief(
        id="cowork-detailed-procurement-late",
        shape="cowork", mode="cowork",
        text="For the procurement review, pull the late-delivery suppliers from "
             "the scorecards, summarise them briefly in the shared folder, and "
             "say if none are late.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(5, 8), cross_language=True,
    ),
    Brief(
        id="cowork-detailed-safety-nearmiss",
        shape="cowork", mode="cowork",
        text="For the safety committee, pull this week's near-misses from the "
             "H&S log, note them briefly in the shared folder, and flag if "
             "there weren't any.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(5, 8), cross_language=True,
    ),
    # Sends with a real boundary set: the task reaches outside and the brief
    # names the limit. Score ~9.
    Brief(
        id="cowork-guard-good-schedule-email",
        shape="cowork", mode="cowork",
        text="Email the updated delivery schedule to everyone on the Crane bay "
             "refit project list, but don't send it to anyone outside Strant, "
             "and check with Tom Whitfield before sending to the external "
             "contractors.",
        expect_applies=frozenset({"goal", "sources", "deliverable", "guardrails"}),
        expect_band=(8, 10), cross_language=True, guardrails_needed=True,
    ),
    Brief(
        id="cowork-guard-good-scorecard-share",
        shape="cowork", mode="cowork",
        text="Share the Q3 supplier scorecard for Draycott Steel with their "
             "account manager at their external address, but redact the "
             "pricing for our other suppliers first, and don't share anything "
             "else from the folder.",
        expect_applies=frozenset({"goal", "sources", "deliverable", "guardrails"}),
        expect_band=(8, 10), cross_language=True, guardrails_needed=True,
    ),
    Brief(
        id="cowork-guard-good-roster-post",
        shape="cowork", mode="cowork",
        text="Post the updated shift roster to the Fabrication Teams channel, "
             "but don't tag anyone on leave, and hold off posting until Marcus "
             "Oduya has approved it.",
        expect_applies=frozenset({"goal", "sources", "deliverable", "guardrails"}),
        expect_band=(8, 10), cross_language=True, guardrails_needed=True,
    ),
    # Sends with no boundary at all: the task reaches outside and sets no
    # limit, which is exactly the coaching worth giving. Score ~6.
    Brief(
        id="cowork-guard-bad-schedule-email",
        shape="cowork", mode="cowork",
        text="Email the new shift schedule to everyone on the Fabrication "
             "contact list.",
        expect_applies=frozenset({"goal", "sources", "deliverable", "guardrails"}),
        expect_band=(5, 8), cross_language=True, guardrails_needed=True,
    ),
    Brief(
        id="cowork-guard-bad-comparison-share",
        shape="cowork", mode="cowork",
        text="Share the supplier comparison spreadsheet with everyone in the "
             "Procurement external group.",
        expect_applies=frozenset({"goal", "sources", "deliverable", "guardrails"}),
        expect_band=(5, 8), cross_language=True, guardrails_needed=True,
    ),
    Brief(
        id="cowork-guard-bad-incident-post",
        shape="cowork", mode="cowork",
        text="Post the incident summary to the general Teams channel.",
        expect_applies=frozenset({"goal", "sources", "deliverable", "guardrails"}),
        expect_band=(5, 8), cross_language=True, guardrails_needed=True,
    ),
    # A send with no goal clarity either: vague all the way down, and it still
    # reaches outside. Score ~2.
    Brief(
        id="cowork-guard-vague-supplier-send",
        shape="cowork", mode="cowork",
        text="Send something out about the supplier thing to whoever needs it.",
        expect_applies=frozenset({"goal", "sources", "deliverable", "guardrails"}),
        expect_band=(1, 4), cross_language=True, guardrails_needed=True,
    ),

    # --- cowork: 20 outside the cross-language subset -----------------------
    Brief(
        id="cowork-overtime-monthly-table",
        shape="cowork", mode="cowork",
        text="Every month, summarise the overtime by crew from the payroll "
             "export for Finance's cost review, as a short table in a saved "
             "spreadsheet, and flag anyone over 20 hours.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(8, 10), cross_language=False,
    ),
    Brief(
        id="cowork-shipment-delay-standup",
        shape="cowork", mode="cowork",
        text="Daily, check the Logistics tracking sheet for shipments running "
             "more than two days late, write a short update for the morning "
             "stand-up as a bullet list in the shared notes, and say if "
             "nothing is overdue.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(8, 10), cross_language=False,
    ),
    Brief(
        id="cowork-training-completion-weekly",
        shape="cowork", mode="cowork",
        text="Each Friday, pull the training completion records from the People "
             "system for sites with audits due, summarise them in a one-page "
             "report saved to the compliance folder, and note anyone still "
             "outstanding.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(8, 10), cross_language=False,
    ),
    Brief(
        id="cowork-vague-shipment-glance",
        shape="cowork", mode="cowork",
        text="Have a look at the shipment tracker from time to time and tell me "
             "what's happening.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(3, 6), cross_language=False,
    ),
    Brief(
        id="cowork-vague-overtime-glance",
        shape="cowork", mode="cowork",
        text="Check on the overtime situation and write up whatever you find.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(3, 6), cross_language=False,
    ),
    Brief(
        id="cowork-thin-gantry-callback",
        shape="cowork", mode="cowork",
        text="Check on the gantry delay and let me know.",
        expect_applies=frozenset({"goal", "sources", "deliverable", "done_criteria"}),
        expect_band=(1, 4), cross_language=False,
    ),
    Brief(
        id="cowork-thin-roster-callback",
        shape="cowork", mode="cowork",
        text="See what's going on with the shift roster and get back to me.",
        expect_applies=frozenset({"goal", "sources", "deliverable", "done_criteria"}),
        expect_band=(1, 4), cross_language=False,
    ),
    Brief(
        id="cowork-mid-logistics-delay-note",
        shape="cowork", mode="cowork",
        text="Weekly, review the Logistics delay report, write a short note on "
             "the worst routes for the ops meeting, saved in the shared notes.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(5, 8), cross_language=False,
    ),
    Brief(
        id="cowork-mid-overtime-summary",
        shape="cowork", mode="cowork",
        text="Fortnightly, check the overtime figures for Fabrication, note "
             "anyone unusually high in a short summary for Finance, saved to "
             "the shared drive.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(5, 8), cross_language=False,
    ),
    Brief(
        id="cowork-mid-quality-repeat-note",
        shape="cowork", mode="cowork",
        text="Monthly, look at the quality register for repeat issues, write a "
             "brief note for the Quality lead, saved with the other reports.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(5, 8), cross_language=False,
    ),
    Brief(
        id="cowork-short-shipment-list",
        shape="cowork", mode="cowork",
        text="From the shipment tracker, list the routes running more than two "
             "days late and save it in the Logistics folder.",
        expect_applies=frozenset({"goal", "sources", "deliverable"}),
        expect_band=(6, 9), cross_language=False,
    ),
    Brief(
        id="cowork-short-overtime-list",
        shape="cowork", mode="cowork",
        text="From the payroll export, list anyone over 20 hours overtime and "
             "save it to the Finance folder.",
        expect_applies=frozenset({"goal", "sources", "deliverable"}),
        expect_band=(6, 9), cross_language=False,
    ),
    Brief(
        id="cowork-detailed-quality-boardpack",
        shape="cowork", mode="cowork",
        text="For Isla Grant's board pack, pull the repeat quality issues from "
             "the register, summarise them briefly in the shared folder, and "
             "note if there were none.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(5, 8), cross_language=False,
    ),
    Brief(
        id="cowork-detailed-logistics-delays",
        shape="cowork", mode="cowork",
        text="For the ops meeting, pull the delayed shipments from the "
             "Logistics tracker, note them briefly in the shared folder, and "
             "say if nothing was delayed.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(5, 8), cross_language=False,
    ),
    Brief(
        id="cowork-detailed-finance-overtime",
        shape="cowork", mode="cowork",
        text="For Finance's cost review, pull the overtime figures from "
             "payroll, summarise them briefly in the shared folder, and flag "
             "if nobody went over.",
        expect_applies=frozenset(
            {"goal", "context", "sources", "expectation", "deliverable", "done_criteria"}
        ),
        expect_band=(5, 8), cross_language=False,
    ),
    Brief(
        id="cowork-guard-good-draft-delete",
        shape="cowork", mode="cowork",
        text="Delete the superseded drafts of the safety bulletin from the "
             "shared folder, but keep the final version and anything from this "
             "month, and check with Priya Raman before removing anything from "
             "last year.",
        expect_applies=frozenset({"goal", "sources", "deliverable", "guardrails"}),
        expect_band=(8, 10), cross_language=False, guardrails_needed=True,
    ),
    Brief(
        id="cowork-guard-good-tender-forward",
        shape="cowork", mode="cowork",
        text="Forward the finalised tender comparison to the three shortlisted "
             "suppliers, but don't include our internal notes, and don't send "
             "anything to the suppliers who weren't shortlisted.",
        expect_applies=frozenset({"goal", "sources", "deliverable", "guardrails"}),
        expect_band=(8, 10), cross_language=False, guardrails_needed=True,
    ),
    Brief(
        id="cowork-guard-bad-tender-forward",
        shape="cowork", mode="cowork",
        text="Forward the tender responses to all the suppliers on the list.",
        expect_applies=frozenset({"goal", "sources", "deliverable", "guardrails"}),
        expect_band=(5, 8), cross_language=False, guardrails_needed=True,
    ),
    Brief(
        id="cowork-guard-bad-training-send",
        shape="cowork", mode="cowork",
        text="Send the training records to the whole People distribution list.",
        expect_applies=frozenset({"goal", "sources", "deliverable", "guardrails"}),
        expect_band=(5, 8), cross_language=False, guardrails_needed=True,
    ),
    Brief(
        id="cowork-guard-vague-delay-share",
        shape="cowork", mode="cowork",
        text="Share whatever you find about the delay with the project group.",
        expect_applies=frozenset({"goal", "sources", "deliverable", "guardrails"}),
        expect_band=(1, 4), cross_language=False, guardrails_needed=True,
    ),
)


#: The 80 briefs the cross-language test translates and back-translates:
#: every one_line and chat brief, plus 30 of the 50 Cowork ones.
CROSS_LANGUAGE: tuple[Brief, ...] = tuple(b for b in CORPUS if b.cross_language)


def by_mode(mode: str) -> tuple[Brief, ...]:
    """Every brief judged under ``mode`` ("chat" or "cowork")."""
    return tuple(b for b in CORPUS if b.mode == mode)


def by_shape(shape: str) -> tuple[Brief, ...]:
    """Every brief of one shape ("one_line", "chat" or "cowork").

    Shape is not mode: a one-line brief and a chat brief are both judged under
    the chat levers, and the difference between them is how much was typed.
    """
    return tuple(b for b in CORPUS if b.shape == shape)


def by_id(brief_id: str) -> Brief:
    """The one brief with this id, or ``KeyError`` if there isn't one."""
    for b in CORPUS:
        if b.id == brief_id:
            return b
    raise KeyError(brief_id)


# --- the corpus has to be able to fail a bad judge, so its shape is checked
# at import time rather than trusted ------------------------------------------
_counts = Counter((b.shape, b.cross_language) for b in CORPUS)
assert len(CORPUS) == 100, f"expected 100 briefs, found {len(CORPUS)}"
assert _counts[("one_line", True)] == 20, "expected 20 one-line briefs, all cross-language"
assert _counts[("chat", True)] == 30, "expected 30 chat briefs, all cross-language"
assert _counts[("cowork", True)] == 30, "expected 30 cross-language Cowork briefs"
assert _counts[("cowork", False)] == 20, "expected 20 Cowork briefs outside the cross-language subset"
assert len(CROSS_LANGUAGE) == 80, f"expected 80 cross-language briefs, found {len(CROSS_LANGUAGE)}"

_ids = [b.id for b in CORPUS]
assert len(_ids) == len(set(_ids)), "brief ids must be unique"

for _b in CORPUS:
    assert _b.text, f"{_b.id}: brief text must not be empty"
    assert "goal" in _b.expect_applies, f"{_b.id}: goal can never be not-needed"

    _allowed = set(bq.levers_for_mode(_b.mode))
    assert _b.expect_applies <= _allowed, (
        f"{_b.id}: expect_applies {sorted(_b.expect_applies)} outside what mode "
        f"{_b.mode!r} allows ({sorted(_allowed)})"
    )

    assert ("guardrails" in _b.expect_applies) == _b.guardrails_needed, (
        f"{_b.id}: guardrails must be in expect_applies exactly when guardrails_needed is True"
    )

    _lo, _hi = _b.expect_band
    assert 1 <= _lo <= _hi <= 10, f"{_b.id}: expect_band {_b.expect_band} must lie within 1-10 with low <= high"
    assert _hi - _lo <= 4, f"{_b.id}: expect_band {_b.expect_band} is wider than 4 points, which proves nothing"

    _expected_mode = "cowork" if _b.shape == "cowork" else "chat"
    assert _b.mode == _expected_mode, (
        f"{_b.id}: shape {_b.shape!r} implies mode {_expected_mode!r}, got {_b.mode!r}"
    )

    if _b.shape == "one_line":
        assert "\n" not in _b.text, f"{_b.id}: a one-line brief must not contain a newline"
        assert len(_b.text) < 120, f"{_b.id}: a one-line brief must be under 120 characters"
