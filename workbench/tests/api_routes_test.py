"""Freeze the HTTP and WebSocket routes exposed by the explicit route tables in server.py."""

import ast
from pathlib import Path
import sys
import unittest

WORKBENCH = Path(__file__).resolve().parents[1]
SNAPSHOT = Path(__file__).with_name("api_routes.snapshot")
sys.path.insert(0, str(WORKBENCH))

import server  # noqa: E402

DISPATCH_PREFIXES = {"/api/sessions/", "/api/waves/"}


def parse(filename):
    return ast.parse((WORKBENCH / filename).read_text(encoding="utf-8"))


def assigned(scope, name):
    return next(node.value for node in ast.walk(scope) if isinstance(node, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == name for target in node.targets))


def values(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, (ast.Set, ast.Tuple, ast.List)):
        return {value for item in node.elts for value in values(item)}
    return set()


def compared_values(scope, selector):
    result = set()
    for node in ast.walk(scope):
        if isinstance(node, ast.Compare) and ast.unparse(node.left) == selector:
            for operator, comparator in zip(node.ops, node.comparators, strict=True):
                if isinstance(operator, (ast.Eq, ast.In, ast.NotEq)):
                    result.update(values(comparator))
    return result


def method(filename, class_name, name):
    cls = next(node for node in parse(filename).body if isinstance(node, ast.ClassDef) and node.name == class_name)
    return next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == name)


def handler_methods(handler):
    """Names of WorkbenchHandler methods a route-table handler calls."""
    code = handler.__code__
    names = set(code.co_names)
    for const in code.co_consts:
        if hasattr(const, "co_names"):
            names.update(const.co_names)
    return {name for name in names if name.startswith(("handle_", "dispatch_"))}


class ApiRoutes(unittest.TestCase):
    def test_route_tables_call_existing_handlers(self):
        tables = [*server.GET_ROUTES.values(), *server.STREAM_ROUTES.values(),
                  *(handler for _, handler in server.GET_PREFIX_ROUTES),
                  *(handler for _, handler in server.STREAM_PREFIX_ROUTES),
                  *(route.handler for route in server.POST_ROUTES.values()),
                  *(route.handler for _, route in server.POST_PREFIX_ROUTES)]
        for handler in tables:
            called = handler_methods(handler)
            self.assertTrue(called, handler)
            names = set(handler.__code__.co_names)
            owners = [getattr(server, name) for name in names if name.endswith("Routes")]
            for name in called:
                self.assertTrue(callable(getattr(server.WorkbenchHandler, name, None)), name)
                if owners:
                    self.assertTrue(any(name in vars(owner) for owner in owners), (name, owners))
        for route in [*server.POST_ROUTES.values(), *(route for _, route in server.POST_PREFIX_ROUTES)]:
            self.assertIn(route.stage, {"", "early", "installation"})

    def test_post_gates_match_the_pre_split_sets(self):
        # Literal copies of the former do_POST `test_allowed` and `state_handlers` sets.
        test_allowed = {
            "/api/projects/upsert", "/api/categories/upsert", "/api/dispatch/log",
            "/api/attachments/upload", "/api/attachments/link-local", "/api/overview/reconcile",
            "/api/attachments/bindings/apply", "/api/attachments/bindings/rollback",
            "/api/schedules/create", "/api/local-schedules/upsert", "/api/tasks/complete",
            "/api/source/delete", "/api/llm/chat/clear", "/api/memory", "/api/brief/refresh",
            "/api/sync/manual/preview", "/api/sync/manual/confirm", "/api/migration/legacy",
            "/api/llm/chat", "/api/wechat/analyze/start", "/api/wechat/candidates",
            "/api/wechat/adopt-proposals", "/api/llm/parse-text-proposals", "/api/llm/generate-prompt",
        }
        state_handlers = {
            "/api/overview/reconcile", "/api/source/conflict", "/api/attachments/upload",
            "/api/attachments/link-local", "/api/projects/upsert", "/api/local-schedules/upsert",
            "/api/schedules/create", "/api/categories/upsert", "/api/tasks/complete", "/api/source/update",
            "/api/wechat/adopt-proposals", "/api/wechat/candidates",
        }
        routes = server.POST_ROUTES
        self.assertEqual({path for path, route in routes.items() if route.test_allowed is True}, test_allowed)
        self.assertEqual({path for path, route in routes.items() if route.state_write}, state_handlers)
        conditional = {path: route.test_allowed for path, route in routes.items() if callable(route.test_allowed)}
        self.assertEqual(set(conditional), {"/api/dispatch/send"})
        self.assertTrue(conditional["/api/dispatch/send"]({"channel": "direct_chat"}))
        self.assertFalse(conditional["/api/dispatch/send"]({"channel": "orca"}))
        self.assertFalse(conditional["/api/dispatch/send"]({}))
        early = {path for path, route in routes.items() if route.stage == "early"}
        self.assertEqual(early, {"/api/sessions", "/api/waves", "/api/assistant-accounts", "/api/endpoint-profiles"})
        installation = {path for path, route in routes.items() if route.stage == "installation"}
        self.assertEqual(installation, {"/api/update", "/api/settings/google-preferences"})
        prefix_stages = {prefix: route.stage for prefix, route in server.POST_PREFIX_ROUTES}
        self.assertEqual(prefix_stages, {"/api/sessions/": "early", "/api/waves/": "early",
                                         "/api/setup/": "installation"})
        for _, route in server.POST_PREFIX_ROUTES:
            self.assertFalse(route.test_allowed or route.state_write)

    def test_route_inventory_matches_snapshot(self):
        routes = set()
        routes.update(f"GET {path}" for path in server.GET_ROUTES)
        routes.update(f"GET {path}" for path in server.STREAM_ROUTES)
        routes.update(f"POST {path}" for path in server.POST_ROUTES)

        get_prefixes = {prefix for prefix, _ in server.GET_PREFIX_ROUTES}
        post_prefixes = {prefix for prefix, _ in server.POST_PREFIX_ROUTES}
        stream_prefixes = {prefix for prefix, _ in server.STREAM_PREFIX_ROUTES}
        self.assertEqual(stream_prefixes, {"/ws/"})
        self.assertTrue(DISPATCH_PREFIXES <= get_prefixes and DISPATCH_PREFIXES <= post_prefixes)
        for prefix in get_prefixes - DISPATCH_PREFIXES:
            routes.add(f"GET {prefix}{{path}}")

        # Unmatched GET paths fall through to the static server, which serves the React build at /.
        serve_static = method("server.py", "WorkbenchHandler", "serve_static")
        self.assertEqual(ast.unparse(assigned(serve_static, "rel")), "parsed.path.lstrip('/') or 'index.html'")
        routes.update({"GET /", "GET /index.html", "GET /{static-file}"})

        # Setup steps come from the onboarding step dispatcher and the installation actions.
        self.assertEqual(post_prefixes - DISPATCH_PREFIXES, {"/api/setup/"})
        onboarding = next(node for node in parse("onboarding_preferences.py").body if isinstance(node, ast.FunctionDef)
                          and node.name == "save_step")
        installation = method("settings_routes.py", "SettingsRoutes", "handle_installation_request")
        steps = compared_values(onboarding, "step") | compared_values(installation, "action")
        routes.update(f"POST /api/setup/{step}" for step in steps)
        # The setup dispatcher uses the final segment, so these also accept an intermediate subpath.
        self.assertEqual(ast.unparse(assigned(installation, "action")), "path.rsplit('/', 1)[-1]")
        routes.add("POST /api/setup/{subpath}/{step}")

        dispatch = parse("dispatch_routes.py")
        rest = method("dispatch_routes.py", "DispatchRoutes", "handle_dispatch_rest")
        resource_regex = ast.literal_eval(assigned(dispatch, "_DISPATCH_RESOURCE").args[0])
        self.assertEqual(resource_regex, r"/api/(sessions|waves)(?:/([A-Za-z0-9_-]+)(?:/(.+))?)?\Z")
        for resource, identifier in (("sessions", "session_id"), ("waves", "wave_id")):
            base = f"/api/{resource}"
            detail = f"{base}/{{{identifier}}}"
            routes.update({f"GET {base}", f"GET {detail}", f"POST {base}"})
            action = method("dispatch_routes.py", "DispatchRoutes", f"dispatch_{resource[:-1]}_action")
            routes.update(f"POST {detail}/{name}" for name in compared_values(action, "action"))
        routes.update(f"GET /api/sessions/{{session_id}}/{action}" for action in compared_values(rest, "action"))

        websocket_regex = ast.literal_eval(assigned(dispatch, "_DISPATCH_WS_SESSION").args[0])
        self.assertEqual(websocket_regex, r"/ws/sessions/([A-Za-z0-9_-]+)\Z")
        routes.add("WS /ws/sessions/{session_id}")
        websocket = method("dispatch_routes.py", "DispatchRoutes", "handle_dispatch_websocket")
        routes.update(f"WS {path}" for path in compared_values(websocket, "parsed.path"))

        expected = SNAPSHOT.read_text(encoding="utf-8").splitlines()
        self.maxDiff = None
        self.assertEqual(sorted(routes), expected)
        print(f"API_ROUTES_OK GET={sum(path.startswith('GET ') for path in routes)} "
              f"POST={sum(path.startswith('POST ') for path in routes)} "
              f"WS={sum(path.startswith('WS ') for path in routes)} total={len(routes)}")


if __name__ == "__main__":
    unittest.main()
