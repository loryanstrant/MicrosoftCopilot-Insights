# Unselect all in tick-list filters

## Problem

Every tick-list filter opens with everything ticked. Someone who wants one or two
names has to untick all the others first. Requested in
[issue 3](https://github.com/loryanstrant/MicrosoftCopilot-Insights/issues/3).

## Users

Anyone reading a report. They know the names they want, not how filters work.

## Flow

1. Open a filter. Everything is ticked and the button says **Unselect all**.
2. Choose **Unselect all**. Every tick clears, the button says **Select all**, and
   the list says "Nothing ticked. The report stays as it is until you tick a choice."
3. Tick one name. The report shows that name only.
4. Tick more names, or choose **Select all** to bring everything back.

## Acceptance criteria

- [ ] Every tick-list filter has one button: **Unselect all** when everything is
  ticked, **Select all** at any other time.
- [ ] The button acts on the whole list, even while searching.
- [ ] Clearing the list does not change the report or send a request.
- [ ] The first tick after clearing filters the report to that one choice.
- [ ] Unticking the last ticked choice clears the list instead of ticking everything.
- [ ] Closing a cleared list without ticking anything brings the old ticks back.
- [ ] **Select all** and **Reset** bring everything back.

## Integration checklist

- [ ] The button keeps its position and styling, below search and above the choices.
- [ ] The cleared message uses words, not colour, and is announced to screen readers.
- [ ] An empty list shows "No options" and no button.
- [ ] Desktop only, per `.agent/screens.yaml`. There is no mobile version.

## Non-goals

- Drop-downs where only one value can be picked.
- A report filtered to nobody. An empty selection still means "All" in the app and API.

## Verification

Node tests cover the selection rules. The installed release package is checked in a
browser: clear, tick one, check the request, **Select all**, **Reset**.
