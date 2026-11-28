import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ProjectsProvider, useProjects } from "@/components/shell/useProjects";
import { createAuth } from "@/lib/auth";
import { CACHE_KEYS, cached, clearCache, invalidate, peek } from "@/lib/cache";
import { uploadLicence } from "@/lib/licence-api";
import { noticesApi } from "@/lib/notices-api";
import { pmoApi, type PmoProjectView } from "@/lib/pmo-api";

import { entitlements, withEntitlements } from "./helpers/entitlements";

vi.mock("@/lib/auth", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/auth")>()),
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

const fetchMock = vi.fn();

beforeEach(() => {
  clearCache();
  fetchMock.mockReset();
  fetchMock.mockImplementation(
    async () => new Response(JSON.stringify({ import_id: "i1", status: "done" }), { status: 200 }),
  );
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** Fills the three cached reads. */
async function fill() {
  await cached(CACHE_KEYS.projects, async () => ["list"]);
  await cached(CACHE_KEYS.portfolioTable, async () => ["table"]);
  await cached(CACHE_KEYS.projectOverview("p1"), async () => ({ name: "Tower" }));
}

const kept = () => ({
  projects: peek(CACHE_KEYS.projects) !== undefined,
  table: peek(CACHE_KEYS.portfolioTable) !== undefined,
  overview: peek(CACHE_KEYS.projectOverview("p1")) !== undefined,
});

const FILE = new File(["x"], "x.xer");
const NOW = "2026-11-27";

// Every write function that can change what the Overview or the project list shows.
const OVERVIEW_ONLY: [string, () => Promise<unknown>][] = [
  ["pmoApi.putPmoSettings", () => pmoApi.putPmoSettings("p1", { currency: "SAR" } as never)],
  ["pmoApi.uploadImport", () => pmoApi.uploadImport("p1", "p6_xer", FILE, null, {})],
  ["pmoApi.confirmMapping", () => pmoApi.confirmMapping("i1", {}, {})],
  ["pmoApi.setBaseline", () => pmoApi.setBaseline("u1", true)],
  ["pmoApi.confirmLinks", () => pmoApi.confirmLinks("p1", ["l1"])],
  ["pmoApi.rejectLinks", () => pmoApi.rejectLinks("p1", ["l1"], "no")],
  ["pmoApi.createLink", () => pmoApi.createLink("p1", {} as never)],
  ["pmoApi.proposeLinks", () => pmoApi.proposeLinks("p1")],
  ["noticesApi.createContract", () => noticesApi.createContract("p1", {} as never)],
  ["noticesApi.startRegister", () => noticesApi.startRegister("c1")],
  ["noticesApi.confirmDuty", () => noticesApi.confirmDuty("d1", {} as never)],
  ["noticesApi.rejectDuty", () => noticesApi.rejectDuty("d1", "no")],
  ["noticesApi.uploadLetter", () => noticesApi.uploadLetter("p1", FILE, null, null)],
  ["noticesApi.addEvent", () => noticesApi.addEvent("c1", {} as never)],
  ["noticesApi.dismissEvent", () => noticesApi.dismissEvent("e1", "no")],
  ["noticesApi.confirmEvent", () => noticesApi.confirmEvent("e1", {} as never)],
  ["noticesApi.editClockStart", () => noticesApi.editClockStart("k1", NOW, "why")],
  ["noticesApi.markClockSent", () => noticesApi.markClockSent("k1", NOW, "doc")],
  ["noticesApi.markReceived", () => noticesApi.markReceived("k1", NOW, null)],
  ["noticesApi.confirmClock", () => noticesApi.confirmClock("k1", null)],
  ["noticesApi.withdrawClock", () => noticesApi.withdrawClock("k1", "no")],
  ["noticesApi.reopenClock", () => noticesApi.reopenClock("k1")],
  ["licence.uploadLicence", () => uploadLicence(FILE)],
];

const WITH_PROJECT_LIST: [string, () => Promise<unknown>][] = [
  ["pmoApi.setContractRole", () => pmoApi.setContractRole("p1", "employer")],
  ["noticesApi.createProject", () => noticesApi.createProject({ name: "T", code: "T" })],
];

describe("a write forgets what it can have changed", () => {
  it.each(OVERVIEW_ONLY)("%s forgets the Overview reads, not the project list", async (_n, run) => {
    await fill();
    await run();
    expect(kept()).toEqual({ projects: true, table: false, overview: false });
  });

  it.each(WITH_PROJECT_LIST)(
    "%s forgets the Overview reads and the project list",
    async (_n, run) => {
      await fill();
      await run();
      expect(kept()).toEqual({ projects: false, table: false, overview: false });
    },
  );

  it("forgets them also when the write failed (it may have changed something first)", async () => {
    await fill();
    fetchMock.mockResolvedValue(new Response(JSON.stringify({ detail: "no" }), { status: 409 }));
    await expect(pmoApi.confirmLinks("p1", ["l1"])).rejects.toThrow();
    expect(kept().table).toBe(false);
  });

  it("a read forgets nothing", async () => {
    await fill();
    await pmoApi.listLinks("p1", {});
    await noticesApi.listContracts("p1");
    expect(kept()).toEqual({ projects: true, table: true, overview: true });
  });

  it("an import seen ended forgets the Overview reads; one still running does not", async () => {
    await fill();
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify({ import_id: "i1", status: "parsing" }), { status: 200 }),
    );
    await pmoApi.getImport("i1");
    expect(kept().table).toBe(true);
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify({ import_id: "i1", status: "done" }), { status: 200 }),
    );
    await pmoApi.getImport("i1");
    expect(kept()).toEqual({ projects: true, table: false, overview: false });
  });
});

describe("the signed-in user changes", () => {
  function manager(subs: (string | null)[]) {
    let call = 0;
    return {
      getUser: vi.fn(async () => {
        const sub = subs[Math.min(call++, subs.length - 1)];
        return sub === null ? null : { access_token: "t", expired: false, profile: { sub } };
      }),
    } as never;
  }

  it("clears the cache when another user is seen, not before", async () => {
    const auth = createAuth(() => manager(["alice", "alice", "bob"]), clearCache);
    await auth.getAccessToken();
    await fill();
    await auth.getAccessToken(); // the same user again
    expect(kept().table).toBe(true);
    await auth.getAccessToken(); // bob
    expect(kept()).toEqual({ projects: false, table: false, overview: false });
  });

  it("clears the cache when the session ends", async () => {
    const auth = createAuth(() => manager(["alice", null]), clearCache);
    await auth.hasSession();
    await fill();
    await auth.hasSession();
    expect(kept().table).toBe(false);
  });

  it("does not clear on the first look at a user", async () => {
    await fill();
    const auth = createAuth(() => manager(["alice"]), clearCache);
    await auth.getAccessToken();
    expect(kept().table).toBe(true);
  });
});

describe("the shell's project list", () => {
  const project = (id: string, name: string): PmoProjectView => ({
    id,
    name,
    code: id.toUpperCase(),
    contract_role: "employer",
    created_at: "2026-11-01T00:00:00Z",
  });

  function Names() {
    const list = useProjects();
    return <p data-testid="names">{list === null ? "loading" : list.map((p) => p.name).join()}</p>;
  }

  it("is asked for once, then again after a write changed it", async () => {
    const list = vi
      .spyOn(pmoApi, "listProjects")
      .mockResolvedValueOnce([project("p1", "Tower")])
      .mockResolvedValueOnce([project("p1", "Tower"), project("p2", "Mall")]);
    render(
      withEntitlements(
        <ProjectsProvider>
          <Names />
        </ProjectsProvider>,
        entitlements({ is_admin: true }),
      ),
    );
    await waitFor(() => expect(screen.getByTestId("names")).toHaveTextContent("Tower"));
    expect(list).toHaveBeenCalledTimes(1);
    await act(async () => invalidate("overview:")); // not its key
    expect(list).toHaveBeenCalledTimes(1);
    await act(async () => invalidate("projects:"));
    await waitFor(() => expect(screen.getByTestId("names")).toHaveTextContent("Tower,Mall"));
    expect(list).toHaveBeenCalledTimes(2);
  });

  it("is not asked for again inside 30 seconds by a second provider", async () => {
    const list = vi.spyOn(pmoApi, "listProjects").mockResolvedValue([project("p1", "Tower")]);
    const view = render(
      withEntitlements(
        <ProjectsProvider>
          <Names />
        </ProjectsProvider>,
        entitlements({ is_admin: true }),
      ),
    );
    await waitFor(() => expect(screen.getByTestId("names")).toHaveTextContent("Tower"));
    view.unmount();
    render(
      withEntitlements(
        <ProjectsProvider>
          <Names />
        </ProjectsProvider>,
        entitlements({ is_admin: true }),
      ),
    );
    await waitFor(() => expect(screen.getByTestId("names")).toHaveTextContent("Tower"));
    expect(list).toHaveBeenCalledTimes(1);
  });
});
