import assert from "node:assert/strict";
import { test } from "node:test";
import { APP_STYLE_INDEX, CHART_COLORS, OTHER_COLOR, OTHER_STYLE_INDEX, STYLE_SLOTS, appStyleIndices, seriesFill, styleColor, topCategories } from "./chartStyles.ts";

const EVERY_SLOT = Array.from({ length: STYLE_SLOTS }, (_, i) => i);

test("one eight-colour palette and thirteen distinct solid style colours", () => {
  assert.equal(new Set(CHART_COLORS).size, 8);
  assert.equal(Object.keys(APP_STYLE_INDEX).length, 12);
  assert.equal(new Set(Object.values(APP_STYLE_INDEX)).size, 12);
  assert.equal(STYLE_SLOTS, 13);
  // Eight hues cover thirteen slots only because the second time round the
  // palette comes back darker. No two slots may end up the same colour.
  assert.equal(new Set(EVERY_SLOT.map(styleColor)).size, STYLE_SLOTS);
  for (const i of EVERY_SLOT) assert.match(styleColor(i), /^#[0-9a-f]{6}$/i);
  assert.equal(styleColor(OTHER_STYLE_INDEX), OTHER_COLOR);
  assert.ok(!CHART_COLORS.includes(OTHER_COLOR));
});
test("known app appearances do not follow ranking or the current subset", () => {
  const names = Object.keys(APP_STYLE_INDEX);
  for (const name of names) {
    assert.equal(appStyleIndices(names, [name]).get(name), APP_STYLE_INDEX[name]);
    assert.equal(appStyleIndices([...names].reverse(), [...names].reverse()).get(name), APP_STYLE_INDEX[name]);
  }
  // These two sit a full cycle apart in the palette: the same hue, one of them
  // darkened. With texture gone that shade is what tells them apart, so no two
  // registered apps may ever paint the same fill.
  assert.notEqual(seriesFill(APP_STYLE_INDEX["Copilot Chat"], 2), seriesFill(APP_STYLE_INDEX["Copilot tasks"], 2));
  assert.equal(new Set(names.map((n) => seriesFill(APP_STYLE_INDEX[n], names.length))).size, names.length);
});
test("unknown apps cannot collide with visible registered app styles", () => {
  const names = ["Copilot Chat", "Word", "New app", "Second new app", "constructor"];
  const styles = appStyleIndices(names, names);
  assert.equal(styles.size, names.length);
  assert.equal(new Set(styles.values()).size, names.length);
  assert.ok(![...styles.values()].includes(OTHER_STYLE_INDEX));
});
test("every series is painted solid, one of them or ten", () => {
  // Was "one series stays plain, two or more use texture": multi-series charts
  // used to return url(#chart-pattern-N). The owner found the result unreadable
  // patchwork, so the count no longer changes the paint at all.
  assert.equal(seriesFill(0, 1), CHART_COLORS[0]);
  assert.equal(seriesFill(0, 2), CHART_COLORS[0]);
  assert.equal(seriesFill(0, 8), CHART_COLORS[0]);
  assert.equal(seriesFill(OTHER_STYLE_INDEX, 8), OTHER_COLOR);
  for (const count of [1, 2, 8]) {
    for (const i of EVERY_SLOT) assert.match(seriesFill(i, count), /^#[0-9a-f]{6}$/i);
  }
});
test("folding preserves every value, reserves Other and never mutates the input", () => {
  const source = Array.from({length:12}, (_,i)=>({name:`App ${i}`,value:12-i}));
  const before = JSON.stringify(source);
  const folded = topCategories(source);
  assert.equal(folded.length, 8);
  assert.equal(folded.at(-1)?.name, "Other");
  assert.deepEqual(folded.at(-1)?.members, ["App 7","App 8","App 9","App 10","App 11"]);
  assert.equal(folded.reduce((n,s)=>n+s.value,0), source.reduce((n,s)=>n+s.value,0));
  assert.equal(JSON.stringify(source),before);
});
test("existing Other is combined only once and stays last", () => {
  const folded = topCategories([{name:"Other",value:4},{name:"A",value:6},{name:"B",value:2},{name:"Other",value:1}],3);
  assert.deepEqual(folded.map(s=>s.name),["A","B","Other"]);
  assert.equal(folded.at(-1)?.value,5);
});
test("zero slices never create an Other and empty input stays empty", () => {
  assert.deepEqual(topCategories([{name:"A",value:0},{name:"B",value:2}]),[{name:"B",value:2}]);
  assert.deepEqual(topCategories([]),[]);
});

/** Every month's bars must still add up to that month's real total. */
function assertTotalsSurvive(
  categories: {name:string;members?:string[]}[],
  months: Record<string,string|number>[],
  names: string[],
) {
  for (const month of months) {
    const source = names.reduce((n,key)=>n+Number(month[key] ?? 0),0);
    const shown = categories.reduce((n,s)=>n+(s.members ?? [s.name]).reduce((m,key)=>m+Number(month[key] ?? 0),0),0);
    assert.equal(shown,source);
  }
}

test("a series too thin to read in every month folds, without losing totals", async () => {
  const {readableAppCategories,APP_PLOT_HEIGHT,MIN_READABLE_BAND} = await import("./chartStyles.ts");
  const names = ["Word","Excel","Teams","Outlook","PowerPoint","OneNote"];
  const slices = [
    {name:"Word",value:500},{name:"Excel",value:400},{name:"Teams",value:300},
    {name:"Outlook",value:200},{name:"PowerPoint",value:100},{name:"OneNote",value:3},
  ];
  const months: Record<string,string|number>[] = [
    {month:"2026-10",Word:250,Excel:200,Teams:150,Outlook:100,PowerPoint:50,OneNote:1},
    {month:"2026-11",Word:250,Excel:200,Teams:150,Outlook:100,PowerPoint:50,OneNote:2},
  ];
  const {categories,domain,thin} = readableAppCategories(slices,months);
  assert.ok(thin);
  // OneNote never reaches a readable band in any month, so it folds.
  const other = categories.find(s=>s.name==="Other");
  assert.ok(other?.members?.includes("OneNote"));
  assert.ok(!categories.some(s=>s.name==="OneNote"));
  // Other is itself readable once it has absorbed enough.
  const tallestOther = Math.max(...months.map(m=>(other!.members ?? []).reduce((n,k)=>n+Number(m[k] ?? 0),0)));
  assert.ok(tallestOther*APP_PLOT_HEIGHT/domain>=MIN_READABLE_BAND);
  assertTotalsSurvive(categories,months,names);
});

test("one sparse month never folds the named apps away (regression)", async () => {
  // Issue: api/usage.py returns every calendar month, sparse ones included, and
  // the old per-month thinness test folded any series that dipped below 12px in
  // a SINGLE month. With a sparse month that is every series at once, so the
  // chart lost its apps entirely and showed one grey "Other" band.
  const {readableAppCategories} = await import("./chartStyles.ts");
  const names = ["Copilot Chat","Cowork","Outlook","Teams","Word","Excel"];
  const slices = [
    {name:"Copilot Chat",value:600},{name:"Cowork",value:500},{name:"Outlook",value:300},
    {name:"Teams",value:250},{name:"Word",value:200},{name:"Excel",value:150},
  ];
  const months: Record<string,string|number>[] = [
    // The sparse month: one conversation per app, the shape that used to fold everything.
    {month:"2026-09","Copilot Chat":1,Cowork:1,Outlook:1,Teams:1,Word:1,Excel:1},
    {month:"2026-10","Copilot Chat":300,Cowork:250,Outlook:150,Teams:125,Word:100,Excel:75},
    {month:"2026-11","Copilot Chat":299,Cowork:249,Outlook:149,Teams:124,Word:99,Excel:74},
  ];
  const {categories,thin} = readableAppCategories(slices,months);
  assert.equal(thin,false);
  assert.deepEqual(categories.map(s=>s.name).sort(),[...names].sort());
  assert.ok(!categories.some(s=>s.name==="Other"));
  assertTotalsSurvive(categories,months,names);
});

test("at least four named apps survive however thin their bands are", async () => {
  const {readableAppCategories,APP_PLOT_HEIGHT,MIN_READABLE_BAND,MIN_NAMED_APPS} = await import("./chartStyles.ts");
  // One app dwarfs eight others, so every one of the eight is under the
  // threshold. The chart must still name apps rather than collapse to Other.
  // A dropped from 900 to 5000 when the threshold came down from twelve pixels
  // to four: the eight small apps have to be genuinely invisible to test this.
  const sizes: Record<string,number> = {A:5000,B:20,C:19,D:18,E:17,F:16,G:15,H:14,I:13};
  const names = Object.keys(sizes);
  const slices = names.map(name=>({name,value:sizes[name]}));
  const months: Record<string,string|number>[] = [{month:"2026-11",...sizes}];
  const {categories,domain} = readableAppCategories(slices,months);
  const namedShown = categories.filter(s=>s.name!=="Other");
  assert.equal(namedShown.length,MIN_NAMED_APPS);
  assert.deepEqual(namedShown.map(s=>s.name),["A","B","C","D"]);
  // B, C and D are kept despite being individually unreadable — the floor wins.
  assert.ok(sizes.B*APP_PLOT_HEIGHT/domain<MIN_READABLE_BAND);
  assertTotalsSurvive(categories,months,names);
});

test("a tie in size never folds away a floor-protected app (regression)", async () => {
  // The floor picks its four by value DESCENDING with an alphabetical
  // tie-break, so on a tie the alphabetically-earlier app is the protected
  // one. The Other-is-too-thin loop used to pick its victim with a plain
  // ASCENDING sort and no tie-break: stable sorting then handed it that same
  // protected app, so D was folded away and E — identical in size and not
  // protected — stayed on the chart.
  const {readableAppCategories} = await import("./chartStyles.ts");
  const sizes: Record<string,number> = {A:500,B:100,C:50,D:40,E:40,F:1};
  const names = Object.keys(sizes);
  const slices = names.map(name=>({name,value:sizes[name]}));
  const months: Record<string,string|number>[] = [{month:"2026-11",...sizes}];
  const {categories} = readableAppCategories(slices,months);
  const namedShown = categories.filter(s=>s.name!=="Other").map(s=>s.name);
  assert.deepEqual(namedShown,["A","B","C","D"]);
  assert.ok(categories.find(s=>s.name==="Other")?.members?.includes("E"));
  assertTotalsSurvive(categories,months,names);
});

test("fewer apps than the floor are all kept, however small", async () => {
  const {readableAppCategories} = await import("./chartStyles.ts");
  const names = ["Word","Excel","Teams"];
  const slices = [{name:"Word",value:500},{name:"Excel",value:1},{name:"Teams",value:200}];
  const months: Record<string,string|number>[] = [
    {month:"2026-10",Word:300,Excel:0,Teams:100},{month:"2026-11",Word:200,Excel:1,Teams:100},
  ];
  const {categories,thin} = readableAppCategories(slices,months);
  assert.equal(thin,false);
  assert.deepEqual(categories.map(s=>s.name).sort(),[...names].sort());
  assertTotalsSurvive(categories,months,names);
});
