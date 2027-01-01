import { describe, expect, it } from "vitest";
import {
  datesOverlapInclusive,
  resolveActiveYearAndTerm,
  type MobileFixtureApiJson,
  type MobileFixtureTerm,
  type MobileFixtureTimetable,
  type MobileFixtureYear,
} from "../e2e/mobile-timetable-fixture-helper";

const CS_DEPT_ID = "dept-cs";
const BTCSE_PROG_ID = "prog-btcse";

function createFakeApi({
  years,
  terms = [],
}: {
  years: MobileFixtureYear[];
  terms?: MobileFixtureTerm[];
}) {
  const yearStore = years.map((y) => ({ ...y }));
  const termStore = terms.map((t) => ({ ...t }));
  const mutations: Array<{ method: string; path: string; body?: unknown }> = [];

  const apiJson: MobileFixtureApiJson = async <T>(
    method: "GET" | "POST",
    path: string,
    body?: unknown
  ): Promise<T> => {
    if (method === "GET" && path === "/academics/years?limit=100") {
      return { items: yearStore.map((y) => ({ ...y })) } as T;
    }

    if (method === "GET" && path.startsWith("/academics/terms?academic_year_id=")) {
      const yearId = path.split("academic_year_id=")[1]?.split("&")[0] ?? "";
      return {
        items: termStore.filter((t) => t.academic_year_id === yearId).map((t) => ({ ...t })),
      } as T;
    }

    mutations.push({ method, path, body });

    if (method === "POST" && path === "/academics/years") {
      const payload = body as { name: string; code: string; start_date: string; end_date: string };
      const created: MobileFixtureYear = {
        id: `yr-${payload.code.toLowerCase()}`,
        code: payload.code,
        name: payload.name,
        start_date: payload.start_date,
        end_date: payload.end_date,
        status: "draft",
      };
      yearStore.push(created);
      return { ...created } as T;
    }

    const yrStatusMatch = path.match(/^\/academics\/years\/([^/]+)\/status$/);
    if (method === "POST" && yrStatusMatch) {
      const yearId = yrStatusMatch[1];
      const payload = body as { status: string };
      const target = yearStore.find((y) => y.id === yearId);
      if (!target) throw new Error(`Year ${yearId} not found`);

      if (payload.status === "active") {
        const overlapping = yearStore.find(
          (y) =>
            y.id !== target.id &&
            y.status !== "archived" &&
            datesOverlapInclusive(target.start_date, target.end_date, y.start_date, y.end_date)
        );
        if (overlapping) {
          throw new Error(
            `Backend 409 ACADEMIC_YEAR_OVERLAP: overlaps '${overlapping.code}'`
          );
        }
        const otherActive = yearStore.find((y) => y.id !== target.id && y.status === "active");
        if (otherActive) {
          throw new Error(
            `Backend 409 ACTIVE_ACADEMIC_YEAR_EXISTS: '${otherActive.code}' is active`
          );
        }
      }
      target.status = payload.status;
      return { ...target } as T;
    }

    if (method === "POST" && path === "/academics/terms") {
      const payload = body as {
        academic_year_id: string;
        name: string;
        code: string;
        start_date: string;
        end_date: string;
      };
      const created: MobileFixtureTerm = {
        id: `tm-${payload.code.toLowerCase()}`,
        academic_year_id: payload.academic_year_id,
        code: payload.code,
        name: payload.name,
        start_date: payload.start_date,
        end_date: payload.end_date,
        status: "draft",
      };
      termStore.push(created);
      return { ...created } as T;
    }

    const tmStatusMatch = path.match(/^\/academics\/terms\/([^/]+)\/status$/);
    if (method === "POST" && tmStatusMatch) {
      const termId = tmStatusMatch[1];
      const payload = body as { status: string };
      const target = termStore.find((t) => t.id === termId);
      if (!target) throw new Error(`Term ${termId} not found`);
      target.status = payload.status;
      return { ...target } as T;
    }

    throw new Error(`Unexpected API call in fake: ${method} ${path}`);
  };

  return { apiJson, yearStore, termStore, mutations };
}

describe("mobile timetable academic year overlap & fixture isolation guard", () => {
  it("matches backend inclusive date-range boundary semantics", () => {
    expect(
      datesOverlapInclusive("2031-07-01", "2032-06-30", "2030-07-01", "2031-06-30")
    ).toBe(false);
    expect(
      datesOverlapInclusive("2031-07-01", "2032-06-30", "2032-07-01", "2033-06-30")
    ).toBe(false);
    expect(
      datesOverlapInclusive("2031-07-01", "2032-06-30", "2031-06-01", "2031-07-01")
    ).toBe(true);
    expect(
      datesOverlapInclusive("2031-07-01", "2032-06-30", "2032-06-30", "2033-06-29")
    ).toBe(true);
  });

  it("allows activating existing draft AY31M when non-archived years do not overlap (excluding AY31M itself)", async () => {
    const { apiJson, yearStore, mutations } = createFakeApi({
      years: [
        {
          id: "yr-prev",
          code: "AY30",
          name: "2030-2031",
          start_date: "2030-07-01",
          end_date: "2031-06-30",
          status: "completed",
        },
        {
          id: "yr-ay31m",
          code: "AY31M",
          name: "2031-2032 Mobile",
          start_date: "2031-07-01",
          end_date: "2032-06-30",
          status: "draft",
        },
        {
          id: "yr-next",
          code: "AY32",
          name: "2032-2033",
          start_date: "2032-07-01",
          end_date: "2033-06-30",
          status: "draft",
        },
      ],
    });

    const term = await resolveActiveYearAndTerm({
      apiJson,
      existingTimetables: [],
      csDeptId: CS_DEPT_ID,
      btcseProgramId: BTCSE_PROG_ID,
    });

    expect(term.academic_year_id).toBe("yr-ay31m");
    expect(term.status).toBe("active");
    expect(term.code).toBe("FALL31M");
    expect(yearStore.find((y) => y.id === "yr-ay31m")?.status).toBe("active");
    expect(yearStore.find((y) => y.id === "yr-prev")?.status).toBe("completed");
    expect(yearStore.find((y) => y.id === "yr-next")?.status).toBe("draft");
    expect(mutations.map((m) => `${m.method} ${m.path}`)).toEqual([
      "POST /academics/years/yr-ay31m/status",
      "POST /academics/terms",
      `POST /academics/terms/${term.id}/status`,
    ]);
  });

  it("fails closed when existing draft AY31M overlaps a non-archived year and leaves all year statuses untouched", async () => {
    const { apiJson, yearStore, mutations } = createFakeApi({
      years: [
        {
          id: "yr-ay31m",
          code: "AY31M",
          name: "2031-2032 Mobile",
          start_date: "2031-07-01",
          end_date: "2032-06-30",
          status: "draft",
        },
        {
          id: "yr-overlap",
          code: "AY32X",
          name: "Overlapping Boundary Year",
          start_date: "2032-06-30",
          end_date: "2033-06-29",
          status: "completed",
        },
      ],
    });

    await expect(
      resolveActiveYearAndTerm({
        apiJson,
        existingTimetables: [],
        csDeptId: CS_DEPT_ID,
        btcseProgramId: BTCSE_PROG_ID,
      })
    ).rejects.toThrow(/Fixture precondition failed:.*AY31M.*overlaps existing non-archived year 'AY32X'/);

    expect(yearStore.find((y) => y.id === "yr-ay31m")?.status).toBe("draft");
    expect(yearStore.find((y) => y.id === "yr-overlap")?.status).toBe("completed");
    expect(mutations).toEqual([]);
  });

  it("fails closed when custom-dated draft AY31M overlaps another non-archived year outside 2031-07-01..2032-06-30", async () => {
    const { apiJson, yearStore, mutations } = createFakeApi({
      years: [
        {
          id: "yr-ay31m",
          code: "AY31M",
          name: "Custom Draft AY31M",
          start_date: "2033-01-01",
          end_date: "2033-12-31",
          status: "draft",
        },
        {
          id: "yr-other",
          code: "AY33",
          name: "2033 Draft",
          start_date: "2033-07-01",
          end_date: "2034-06-30",
          status: "draft",
        },
      ],
    });

    await expect(
      resolveActiveYearAndTerm({
        apiJson,
        existingTimetables: [],
        csDeptId: CS_DEPT_ID,
        btcseProgramId: BTCSE_PROG_ID,
      })
    ).rejects.toThrow(/Fixture precondition failed:.*AY31M.*overlaps existing non-archived year 'AY33'/);

    expect(yearStore.find((y) => y.id === "yr-ay31m")?.status).toBe("draft");
    expect(yearStore.find((y) => y.id === "yr-other")?.status).toBe("draft");
    expect(mutations).toEqual([]);
  });

  it("allows activating existing draft AY31M when the overlapping year is archived (matching backend archived-year rules)", async () => {
    const { apiJson, yearStore, mutations } = createFakeApi({
      years: [
        {
          id: "yr-archived",
          code: "AY31_ARC",
          name: "Archived 2031-2032",
          start_date: "2031-07-01",
          end_date: "2032-06-30",
          status: "archived",
        },
        {
          id: "yr-ay31m",
          code: "AY31M",
          name: "2031-2032 Mobile",
          start_date: "2031-07-01",
          end_date: "2032-06-30",
          status: "draft",
        },
      ],
    });

    const term = await resolveActiveYearAndTerm({
      apiJson,
      existingTimetables: [],
      csDeptId: CS_DEPT_ID,
      btcseProgramId: BTCSE_PROG_ID,
    });

    expect(term.academic_year_id).toBe("yr-ay31m");
    expect(term.status).toBe("active");
    expect(yearStore.find((y) => y.id === "yr-ay31m")?.status).toBe("active");
    expect(yearStore.find((y) => y.id === "yr-archived")?.status).toBe("archived");
    expect(mutations.map((m) => `${m.method} ${m.path}`)).toEqual([
      "POST /academics/years/yr-ay31m/status",
      "POST /academics/terms",
      `POST /academics/terms/${term.id}/status`,
    ]);
  });

  it("preserves existing active academic-year path and avoids mutating unrelated years or occupied active terms", async () => {
    const existingTimetables: MobileFixtureTimetable[] = [
      {
        id: "tt-desktop",
        academic_term_id: "tm-fall30",
        department_id: CS_DEPT_ID,
        program_id: BTCSE_PROG_ID,
        name: "BTCSE Fall 2030",
        version_number: 1,
        status: "published",
        session_count: 2,
      },
    ];
    const { apiJson, yearStore, termStore, mutations } = createFakeApi({
      years: [
        {
          id: "yr-ay30",
          code: "AY30",
          name: "2030-2031",
          start_date: "2030-07-01",
          end_date: "2031-06-30",
          status: "active",
        },
      ],
      terms: [
        {
          id: "tm-fall30",
          academic_year_id: "yr-ay30",
          code: "FALL30",
          name: "Fall 2030",
          start_date: "2030-08-01",
          end_date: "2030-12-15",
          status: "active",
        },
      ],
    });

    const term = await resolveActiveYearAndTerm({
      apiJson,
      existingTimetables,
      csDeptId: CS_DEPT_ID,
      btcseProgramId: BTCSE_PROG_ID,
    });

    expect(term.academic_year_id).toBe("yr-ay30");
    expect(term.code).toBe("MOB31");
    expect(term.start_date).toBe("2030-07-01");
    expect(term.end_date).toBe("2030-07-31");
    expect(term.status).toBe("active");
    expect(yearStore.find((y) => y.id === "yr-ay30")?.status).toBe("active");
    expect(termStore.find((t) => t.id === "tm-fall30")?.status).toBe("active");
    expect(mutations.map((m) => `${m.method} ${m.path}`)).toEqual([
      "POST /academics/terms",
      `POST /academics/terms/${term.id}/status`,
    ]);
  });
});
