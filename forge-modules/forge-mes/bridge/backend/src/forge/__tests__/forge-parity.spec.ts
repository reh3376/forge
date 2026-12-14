/**
 * Guards the vendored copies against drift from the hub:
 *   - src/forge/proto/forge/v1/*.proto  == <repo>/forge-core/contract/proto/forge/v1/*.proto
 *   - src/forge/forge-mes.manifest.json == <repo>/forge-modules/forge-mes/src/python/forge_mes/manifest.json
 *
 * Skipped only when the backend is built outside the forge monorepo (no forge-core contract
 * folder). Inside it, a contract file that is missing fails the test: a moved or renamed file
 * is never read as "no hub tree".
 */
import * as fs from "fs";
import * as path from "path";
import { FORGE_MES_MANIFEST, toProtoManifest } from "../forge-manifest";
import { ADAPTER_SERVICE_PROTO, PROTO_DIR, getAdapterService, loadForgeV1 } from "../proto";

const REPO_ROOT = path.resolve(__dirname, "../../../../../../..");
// The Python reference adapter of forge-mes, in the module's own folder (D-17, FB-201).
const MODULE_PACKAGE = path.join(
  REPO_ROOT,
  "forge-modules",
  "forge-mes",
  "src",
  "python",
  "forge_mes"
);
// The proto files are part of forge-core's contract (D-17, FB-227), at the path their imports
// name (forge/v1/<file>.proto).
const CONTRACT = path.join(REPO_ROOT, "forge-core", "contract");
const CONTRACT_PROTO = path.join(CONTRACT, "proto", "forge", "v1");
const hubPresent = fs.existsSync(CONTRACT);
const describeIfHub = hubPresent ? describe : describe.skip;

describeIfHub("vendored hub contract parity", () => {
  it.each(["adapter", "adapter_service", "contextual_record", "enums"])(
    "%s.proto matches the hub copy",
    (name) => {
      const local = fs.readFileSync(
        path.join(PROTO_DIR, "forge", "v1", `${name}.proto`),
        "utf8"
      );
      const hub = fs.readFileSync(path.join(CONTRACT_PROTO, `${name}.proto`), "utf8");
      expect(local).toBe(hub);
    }
  );

  it("forge-mes.manifest.json matches the hub adapter manifest", () => {
    const hub = JSON.parse(
      fs.readFileSync(path.join(MODULE_PACKAGE, "manifest.json"), "utf8")
    );
    expect(FORGE_MES_MANIFEST).toEqual(hub);
  });
});

describe("proto loading", () => {
  it("loads the forge.v1 package and the AdapterService", () => {
    expect(fs.existsSync(ADAPTER_SERVICE_PROTO)).toBe(true);
    const v1 = loadForgeV1();
    expect(v1["ContextualRecord"]).toBeDefined();
    const Service = getAdapterService();
    const methods = Object.keys(Service.service);
    expect(methods).toEqual(
      expect.arrayContaining(["Register", "Configure", "Start", "Stop", "Health", "Ingest"])
    );
  });
});

describe("toProtoManifest", () => {
  it("converts the FACTS manifest to the AdapterManifest wire shape", () => {
    const m = toProtoManifest();
    expect(m.adapter_id).toBe("forge-mes");
    expect(m.tier).toBe("ADAPTER_TIER_MES_MOM");
    expect(m.type).toBe("INGESTION");
    expect(m.capabilities).toEqual({
      read: true,
      write: true,
      subscribe: true,
      backfill: true,
      discover: true,
    });
    expect(m.data_contract.schema_ref).toBe("forge://schemas/forge-mes/v0.1.0");
    expect(m.data_contract.context_fields).toHaveLength(6);
    expect(m.connection_params.length).toBeGreaterThan(10);
    for (const p of m.connection_params) {
      expect(typeof p.default_value).toBe("string");
      expect(typeof p.secret).toBe("boolean");
    }
    expect(m.metadata?.fields["spoke"]).toEqual({ stringValue: "forge-mes" });
  });

  it("honours an adapter id override", () => {
    expect(toProtoManifest(undefined, { adapterId: "forge-mes-staging" }).adapter_id).toBe(
      "forge-mes-staging"
    );
  });
});
