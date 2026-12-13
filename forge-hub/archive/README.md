# Archive of forge-hub

Generated from `archive.json` by `forge archive index`. Do not edit.

What was retired from this directory. The content is not kept in the tree, so it
cannot be read as current; every row names the commit that still holds it.
Read one with `forge archive show <id>`.

| Id | Was | For | Retired | Why | Replaced by | Files |
|---|---|---|---|---|---|---|
| `fats-v1-adapters-register` | FATS spec of the REST register, POST /v1/adapters/register | The API contract of the hub route by which a module could register over REST, with no time exchange and no session. | 2026-12-13 | The route was retired: a module registers with its hub only at gRPC Register (A-1, A-4), and a REST register replaced the admission of a module that held a live gRPC session (adversarial review, 2026-12-12). The owner approved the removal of the spec on 2026-12-13. FB-123. | `forge-hub/fxts/ftts/grpc-hardened-transport.ftts.json (gRPC Register)` | 1 at `8c341b614b3d` |
| `fats-v1-records-ingest` | FATS spec of the REST ingest, POST /v1/records | The API contract of the hub route by which records could be sent over REST, the fallback for a sender that could not use gRPC. | 2026-12-13 | The route was retired: a module sends records to its hub only over gRPC (A-1, A-4), and the route carried no time exchange. The owner approved the removal of the spec on 2026-12-13. FB-123. | `forge-hub/fxts/ftts/grpc-hardened-transport.ftts.json (gRPC Ingest)` | 1 at `8c341b614b3d` |
