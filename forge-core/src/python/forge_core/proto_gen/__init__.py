r"""Generated protobuf stubs (``forge.v1``).

Generated from ``forge-core/contract/proto/forge/v1/*.proto`` (the files lie at the path their
imports name) with the grpc_tools protoc of the locked ``grpcio-tools``, then the imports
rewritten to this package::

    OUT=forge-core/src/python/forge_core/proto_gen
    .venv/bin/python -m grpc_tools.protoc -I forge-core/contract/proto --python_out=$OUT \
        --grpc_python_out=$OUT forge-core/contract/proto/forge/v1/*.proto
    sed -i '' 's/^from forge\.v1 import /from forge_core.proto_gen.forge.v1 import /' \
        forge-core/src/python/forge_core/proto_gen/forge/v1/*.py

``forge-core/tests/core/test_proto_stubs.py`` runs the same recipe into a temporary folder and
holds the checked-in stubs equal to it, so a proto change lands with its stubs.

The Go stubs under ``go/gen`` come from ``cd go && buf generate`` (the same proto files under
``go/proto``, differing only in ``go_package``); ``go/buf.gen.yaml`` runs the generators at the
versions the stubs carry (``go run ...@v1.36.12`` and ``@v1.21.1``), so a regeneration changes
only what the .proto changed. Offline, from the module cache:
``GOPROXY=file://$(go env GOMODCACHE)/cache/download GOSUMDB=off buf generate``.
"""
