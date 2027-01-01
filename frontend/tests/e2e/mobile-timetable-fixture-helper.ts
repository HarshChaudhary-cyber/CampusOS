export type MobileFixtureYear = {
  id: string;
  code: string;
  name: string;
  start_date: string;
  end_date: string;
  status: string;
};

export type MobileFixtureTerm = {
  id: string;
  academic_year_id: string;
  code: string;
  name: string;
  start_date: string;
  end_date: string;
  status: string;
};

export type MobileFixtureTimetable = {
  id: string;
  academic_term_id: string;
  department_id: string;
  program_id: string | null;
  name: string;
  version_number: number;
  status: string;
  session_count: number;
};

export type MobileFixtureApiJson = <T>(
  method: "GET" | "POST",
  path: string,
  body?: unknown
) => Promise<T>;

const MOBILE_FALLBACK_YEAR_CODE = "AY31M";
const MOBILE_FALLBACK_YEAR_NAME = "2031-2032 Mobile";
const MOBILE_FALLBACK_YEAR_START = "2031-07-01";
const MOBILE_FALLBACK_YEAR_END = "2032-06-30";

export function parseIsoDay(isoDate: string): number {
  const [yStr, mStr, dStr] = isoDate.split("-");
  if (!yStr || !mStr || !dStr) {
    throw new Error(`Invalid ISO date '${isoDate}'.`);
  }
  const y = Number(yStr);
  const m = Number(mStr);
  const d = Number(dStr);
  if (Number.isNaN(y) || Number.isNaN(m) || Number.isNaN(d)) {
    throw new Error(`Invalid ISO date '${isoDate}'.`);
  }
  return Math.floor(Date.UTC(y, m - 1, d) / 86_400_000);
}

export function formatIsoDay(epochDay: number): string {
  return new Date(epochDay * 86_400_000).toISOString().slice(0, 10);
}

/**
 * Matches backend PostgreSQL daterange(start, end, '[]') / _dates_overlap() inclusive overlap check.
 */
export function datesOverlapInclusive(
  startA: string,
  endA: string,
  startB: string,
  endB: string
): boolean {
  const aStart = parseIsoDay(startA);
  const aEnd = parseIsoDay(endA);
  const bStart = parseIsoDay(startB);
  const bEnd = parseIsoDay(endB);
  return aStart <= bEnd && bStart <= aEnd;
}

export function findNonOverlappingTermWindow(
  year: MobileFixtureYear,
  existingTerms: MobileFixtureTerm[]
): { start_date: string; end_date: string } {
  const yearStart = parseIsoDay(year.start_date);
  const yearEnd = parseIsoDay(year.end_date);
  const occupied = existingTerms
    .filter((t) => t.status !== "archived")
    .map((t) => ({ start: parseIsoDay(t.start_date), end: parseIsoDay(t.end_date) }))
    .sort((a, b) => a.start - b.start);

  let cursor = yearStart;
  for (const slot of occupied) {
    if (slot.start - cursor >= 2) {
      const end = Math.min(cursor + 30, slot.start - 1);
      return { start_date: formatIsoDay(cursor), end_date: formatIsoDay(end) };
    }
    cursor = Math.max(cursor, slot.end + 1);
  }
  if (yearEnd - cursor >= 1) {
    const end = Math.min(cursor + 30, yearEnd);
    return { start_date: formatIsoDay(cursor), end_date: formatIsoDay(end) };
  }
  throw new Error(
    `Fixture precondition failed: active academic year '${year.code}' has no non-overlapping term window available for mobile timetable fixtures.`
  );
}

export async function resolveActiveYearAndTerm({
  apiJson,
  existingTimetables,
  csDeptId,
  btcseProgramId,
}: {
  apiJson: MobileFixtureApiJson;
  existingTimetables: MobileFixtureTimetable[];
  csDeptId: string;
  btcseProgramId: string;
}): Promise<MobileFixtureTerm> {
  const years = await apiJson<{ items: MobileFixtureYear[] }>("GET", "/academics/years?limit=100");
  let activeYear = years.items.find((y) => y.status === "active");

  if (!activeYear) {
    const mobileYear = years.items.find((y) => y.code === MOBILE_FALLBACK_YEAR_CODE);
    if (mobileYear) {
      if (mobileYear.status !== "draft") {
        throw new Error(
          `Fixture precondition failed: no active academic year exists and ${MOBILE_FALLBACK_YEAR_CODE} is in '${mobileYear.status}' status.`
        );
      }
      const overlapping = years.items.find(
        (y) =>
          y.id !== mobileYear.id &&
          y.status !== "archived" &&
          datesOverlapInclusive(
            mobileYear.start_date,
            mobileYear.end_date,
            y.start_date,
            y.end_date
          )
      );
      if (overlapping) {
        throw new Error(
          `Fixture precondition failed: no active academic year exists and draft ${MOBILE_FALLBACK_YEAR_CODE} (${mobileYear.start_date}..${mobileYear.end_date}) overlaps existing non-archived year '${overlapping.code}' (${overlapping.status}, ${overlapping.start_date}..${overlapping.end_date}).`
        );
      }
      activeYear = await apiJson<MobileFixtureYear>(
        "POST",
        `/academics/years/${mobileYear.id}/status`,
        { status: "active" }
      );
    } else {
      const overlapping = years.items.find(
        (y) =>
          y.status !== "archived" &&
          datesOverlapInclusive(
            MOBILE_FALLBACK_YEAR_START,
            MOBILE_FALLBACK_YEAR_END,
            y.start_date,
            y.end_date
          )
      );
      if (overlapping) {
        throw new Error(
          `Fixture precondition failed: no active academic year exists and fallback window ${MOBILE_FALLBACK_YEAR_START}..${MOBILE_FALLBACK_YEAR_END} overlaps existing year '${overlapping.code}' (${overlapping.status}).`
        );
      }
      const draftYear = await apiJson<MobileFixtureYear>("POST", "/academics/years", {
        name: MOBILE_FALLBACK_YEAR_NAME,
        code: MOBILE_FALLBACK_YEAR_CODE,
        start_date: MOBILE_FALLBACK_YEAR_START,
        end_date: MOBILE_FALLBACK_YEAR_END,
      });
      activeYear = await apiJson<MobileFixtureYear>(
        "POST",
        `/academics/years/${draftYear.id}/status`,
        { status: "active" }
      );
    }
  }

  const terms = await apiJson<{ items: MobileFixtureTerm[] }>(
    "GET",
    `/academics/terms?academic_year_id=${activeYear.id}&limit=100`
  );
  const hasProgTimetableInTerm = (termId: string) =>
    existingTimetables.some(
      (t) =>
        t.academic_term_id === termId &&
        t.department_id === csDeptId &&
        t.program_id === btcseProgramId
    );

  const activeTerms = terms.items.filter((t) => t.status === "active");
  const reusableActiveTerm =
    activeTerms.find(
      (t) => (t.code === "FALL31M" || t.code.startsWith("MOB")) && !hasProgTimetableInTerm(t.id)
    ) ?? activeTerms.find((t) => !hasProgTimetableInTerm(t.id));
  if (reusableActiveTerm) {
    return reusableActiveTerm;
  }

  const reusableDraftMobileTerm = terms.items.find(
    (t) =>
      t.status === "draft" &&
      (t.code === "FALL31M" || t.code.startsWith("MOB")) &&
      !hasProgTimetableInTerm(t.id)
  );
  if (reusableDraftMobileTerm) {
    return apiJson<MobileFixtureTerm>(
      "POST",
      `/academics/terms/${reusableDraftMobileTerm.id}/status`,
      { status: "active" }
    );
  }

  const window = findNonOverlappingTermWindow(activeYear, terms.items);
  const usedCodes = new Set(terms.items.map((t) => t.code.toUpperCase()));
  const baseCode = activeYear.code === MOBILE_FALLBACK_YEAR_CODE ? "FALL31M" : "MOB31";
  let termCode = baseCode;
  let suffix = 1;
  while (usedCodes.has(termCode.toUpperCase())) {
    termCode = `${baseCode}_${suffix++}`;
  }

  const draftTerm = await apiJson<MobileFixtureTerm>("POST", "/academics/terms", {
    academic_year_id: activeYear.id,
    name: `Mobile Timetable Term (${termCode})`,
    code: termCode,
    start_date: window.start_date,
    end_date: window.end_date,
  });
  return apiJson<MobileFixtureTerm>("POST", `/academics/terms/${draftTerm.id}/status`, {
    status: "active",
  });
}
