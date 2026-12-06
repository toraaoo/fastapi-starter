"""Next.js-style file routing: folder conventions, route settings, ordering, conflicts."""

import textwrap
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.middlewares import setup_version_middleware
from app.core.routing import FileRouter, RouteConflictError, RouteDiscoveryError
from app.core.routing.routers.file import path_specificity, segment_to_path


@pytest.fixture
def root(tmp_path, monkeypatch) -> Path:
    """An empty, importable route package."""
    package = tmp_path / f"routes_{tmp_path.name}"
    package.mkdir()
    (package / "__init__.py").write_text("")
    monkeypatch.syspath_prepend(str(tmp_path))
    return package


def write(root: Path, files: dict[str, str]) -> Path:
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(body))
    return root


def client_for(root: Path) -> TestClient:
    app = FastAPI()
    app.include_router(FileRouter(str(root)))
    setup_version_middleware(app, vendor_prefix="test")
    return TestClient(app)


def paths(root: Path) -> list[tuple[str, str]]:
    router = FileRouter(str(root))
    return [(sorted(r.methods)[0], r.path) for r in router.routes]


@pytest.mark.parametrize(
    "folder, segment",
    [
        ("users", "users"),
        ("[user_id]", "{user_id}"),
        ("[...path]", "{path:path}"),
        ("(admin)", None),
    ],
)
def test_segment_to_path(folder, segment):
    assert segment_to_path(folder) == segment


@pytest.mark.parametrize("folder", ["[user-id]", "[]", "users]"])
def test_invalid_segment(folder):
    with pytest.raises(RouteDiscoveryError):
        segment_to_path(folder)


def test_folder_conventions(root):
    handler = "async def get(): return {'ok': True}\n"
    write(
        root,
        {
            "route.py": handler,
            "users/route.py": handler,
            "users/[user_id]/route.py": handler,
            "files/[...path]/route.py": handler,
            "(admin)/stats/route.py": handler,
            "_private/route.py": handler,
            "users/helpers.py": "raise RuntimeError('never imported')\n",
        },
    )

    assert sorted(p for _, p in paths(root)) == [
        "/",
        "/files/{path:path}",
        "/stats",
        "/users",
        "/users/{user_id}",
    ]


def test_path_params_reach_handlers(root):
    write(
        root,
        {
            "items/[item_id]/route.py": """
                async def get(item_id: int):
                    return {"item_id": item_id}
            """,
            "files/[...path]/route.py": """
                async def get(path: str):
                    return {"path": path}
            """,
        },
    )
    client = client_for(root)

    assert client.get("/items/7").json() == {"item_id": 7}
    assert client.get("/files/a/b/c.txt").json() == {"path": "a/b/c.txt"}


def test_handler_styles(root):
    write(
        root,
        {
            "things/route.py": """
                from app.core import routing

                async def get():
                    return "function"

                @routing.post(status_code=201)
                async def create():
                    return "decorated"

                class Things(routing.AppRouter):
                    @routing.get("/extra")
                    async def extra(self):
                        return "class"

                router = Things()
            """,
        },
    )
    client = client_for(root)

    assert client.get("/things").json() == "function"
    response = client.post("/things")
    assert (response.status_code, response.json()) == (201, "decorated")
    assert client.get("/things/extra").json() == "class"


def test_uppercase_names_are_not_handlers(root):
    write(root, {"a/route.py": "async def GET(): ...\nasync def post(): ...\n"})

    assert paths(root) == [("POST", "/a")]


def test_nested_app_routers(root):
    write(
        root,
        {
            "shop/route.py": """
                from fastapi import Depends, Header, HTTPException
                from app.core.routing import AppRouter, get

                def admin_only(x_admin: str = Header(default="")):
                    if x_admin != "yes":
                        raise HTTPException(403)

                class Orders(AppRouter):
                    @get("/{order_id}")
                    async def one(self, order_id: int):
                        return {"order": order_id}

                class Shop(AppRouter):
                    @get()
                    async def index(self):
                        return "shop"

                router = Shop(tags=["Shop"])
                router.include_router(
                    Orders(tags=["Orders"]),
                    prefix="/orders",
                    dependencies=[Depends(admin_only)],
                )
            """,
        },
    )
    client = client_for(root)

    assert client.get("/shop").json() == "shop"
    assert client.get("/shop/orders/5").status_code == 403
    assert client.get("/shop/orders/5", headers={"x-admin": "yes"}).json() == {
        "order": 5
    }
    tags = client.app.openapi()["paths"]["/shop/orders/{order_id}"]["get"]["tags"]
    assert tags == ["Shop", "Orders"]


def test_nested_plain_api_router_fails(root):
    write(
        root,
        {
            "x/route.py": """
                from fastapi import APIRouter

                inner = APIRouter()

                @inner.get("/y")
                async def y(): ...

                router = APIRouter()
                router.include_router(inner)
            """,
        },
    )

    with pytest.raises(RouteDiscoveryError, match="AppRouter.include_router"):
        FileRouter(str(root))


def test_imported_functions_are_not_routes(root):
    write(
        root,
        {
            "_lib/handlers.py": "async def get(): return 'imported'\n",
            "a/route.py": """
                from .._lib.handlers import get  # noqa: F401

                async def post(): return "own"
            """,
        },
    )

    assert paths(root) == [("POST", "/a")]


def test_static_segments_win_over_dynamic(root):
    write(
        root,
        {
            "users/[user_id]/route.py": """
                async def get(user_id: str): return "dynamic"
            """,
            "users/me/route.py": "async def get(): return 'static'\n",
            "users/[...rest]/route.py": "async def get(rest: str): return 'catch-all'\n",
        },
    )
    client = client_for(root)

    assert client.get("/users/me").json() == "static"
    assert client.get("/users/42").json() == "dynamic"
    assert client.get("/users/a/b").json() == "catch-all"


def test_path_specificity():
    assert path_specificity("/users/me") < path_specificity("/users/{id}")
    assert path_specificity("/users/{id}") < path_specificity("/users/{p:path}")
    assert path_specificity("/a/b/{x}") < path_specificity("/a/{x}/b")


def test_route_file_settings(root):
    write(
        root,
        {
            "vault/route.py": """
                from fastapi import Depends, Header, HTTPException

                def require_key(x_key: str = Header(default="")):
                    if x_key != "secret":
                        raise HTTPException(401)

                tags = ["Vault"]
                dependencies = [Depends(require_key)]

                async def get(): return "opened"
            """,
            "open/route.py": "async def get(): return 'open'\n",
        },
    )
    client = client_for(root)

    assert client.get("/vault").status_code == 401
    assert client.get("/vault", headers={"x-key": "secret"}).json() == "opened"
    assert client.get("/open").json() == "open"

    ops = client.app.openapi()["paths"]
    assert ops["/vault"]["get"]["tags"] == ["Vault"]
    assert "tags" not in ops["/open"]["get"]


def test_conflicting_routes_fail(root):
    write(
        root,
        {
            "(a)/users/route.py": "async def get(): ...\n",
            "(b)/users/route.py": "async def get(): ...\n",
        },
    )

    with pytest.raises(RouteConflictError, match="GET /users"):
        FileRouter(str(root))


def test_same_path_different_versions_is_not_a_conflict(root):
    write(
        root,
        {
            "users/route.py": """
                from app.core.routing import get

                @get(version="1.0.0")
                async def v1(): ...

                @get(version="2.0.0")
                async def v2(): ...
            """,
        },
    )

    assert len(FileRouter(str(root)).routes) == 2


def test_broken_route_file_fails(root):
    write(root, {"bad/route.py": "this is not python\n"})

    with pytest.raises(RouteDiscoveryError, match="bad/route.py"):
        FileRouter(str(root))


def test_invalid_router_variable_fails(root):
    write(root, {"x/route.py": "router = 'nope'\n"})

    with pytest.raises(RouteDiscoveryError, match="'router' must be"):
        FileRouter(str(root))


def test_missing_folder_fails(root):
    with pytest.raises(RouteDiscoveryError, match="not found"):
        FileRouter(str(root / "missing"))


def test_folder_must_be_a_package(tmp_path):
    with pytest.raises(RouteDiscoveryError, match="must be a package"):
        FileRouter(str(tmp_path))


def test_relative_imports(root):
    write(
        root,
        {
            "shared.py": "GREETING = 'hi'\n",
            "(group)/users/[user_id]/_helpers.py": "def shout(s): return s.upper()\n",
            "files/[...path]/_util.py": "def clean(p): return p.strip('/')\n",
            "files/[...path]/route.py": """
                from ._util import clean
                from ...shared import GREETING

                async def get(path: str): return f"{GREETING} {clean(path)}"
            """,
            "(group)/users/[user_id]/route.py": """
                from ....shared import GREETING
                from ._helpers import shout

                async def get(user_id: str):
                    return shout(f"{GREETING} {user_id}")
            """,
        },
    )
    client = client_for(root)

    assert client.get("/users/bob").json() == "HI BOB"
    assert client.get("/files/a/b/").json() == "hi a/b"


def test_app_routes():
    from app import create_app

    ops = create_app().openapi()["paths"]

    assert set(ops) >= {"/health", "/users", "/users/{user_id}"}
    assert set(ops["/users"]) == {"get", "post"}
    assert set(ops["/users/{user_id}"]) == {"get", "patch", "delete"}
