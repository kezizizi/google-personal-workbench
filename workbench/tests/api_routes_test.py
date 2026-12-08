"""Freeze the routes exposed by the pre-split HTTP and WebSocket handlers."""

import ast
from pathlib import Path
import unittest

WORKBENCH = Path(__file__).resolve().parents[1]
SNAPSHOT = Path(__file__).with_name("api_routes.snapshot")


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


def compared_values(scope, selector, *, ignore=()):
    result = set()
    for node in ast.walk(scope):
        if isinstance(node, ast.Compare) and node not in ignore and ast.unparse(node.left) == selector:
            for operator, comparator in zip(node.ops, node.comparators, strict=True):
                if isinstance(operator, (ast.Eq, ast.In, ast.NotEq)):
                    result.update(values(comparator))
    return result


def prefixes(handler):
    return {prefix for node in ast.walk(handler) if isinstance(node, ast.Call)
            and ast.unparse(node.func) == "parsed.path.startswith"
            for argument in node.args for prefix in values(argument)}


class ApiRoutes(unittest.TestCase):
    def test_route_inventory_matches_snapshot(self):
        server = parse("server.py")
        handler = next(node for node in server.body if isinstance(node, ast.ClassDef)
                       and node.name == "WorkbenchHandler")
        methods = {node.name: node for node in handler.body if isinstance(node, ast.FunctionDef)}
        routes = set()
        get, post = methods["do_GET"], methods["do_POST"]
        # These two conditions gate existing routes. They must not mask a removed handler.
        post_guards = [node for branch in post.body if isinstance(branch, ast.If)
                       and ("google_sync_config_error()" in ast.unparse(branch.test)
                            or any(isinstance(node, ast.Call) and ast.unparse(node.func) == "test_allowed.add"
                                   for node in ast.walk(branch)))
                       for node in ast.walk(branch.test)]
        for name, method in methods.items():
            if name.startswith("do_"):
                paths = compared_values(method, "parsed.path", ignore=post_guards if method is post else ())
                routes.update(f"{name[3:]} {path}" for path in paths)

        # Read the live selectors. Permission allowlists alone do not register routes.
        routes.update(f"POST {path}" for key in assigned(post, "state_handlers").keys for path in values(key))
        callback = ast.literal_eval(assigned(parse("google_oauth.py"), "CALLBACK_PATH"))
        self.assertEqual(ast.unparse(assigned(get, "allow_oauth_callback")), "parsed.path == CALLBACK_PATH")
        routes.add(f"GET {callback}")
        self.assertEqual(ast.unparse(assigned(get, "rel")), "parsed.path.lstrip('/') or 'index.html'")
        routes.update({"GET /", "GET /index.html", "GET /{static-file}"})
        get_prefixes = prefixes(get)
        self.assertIn("/ws/", get_prefixes)
        for prefix in get_prefixes - {"/ws/"}:
            routes.add(f"GET {prefix}{{path}}")

        onboarding = next(node for node in parse("onboarding.py").body if isinstance(node, ast.FunctionDef)
                          and node.name == "save_step")
        steps = compared_values(onboarding, "step") | compared_values(methods["handle_installation_request"], "action")
        for prefix in prefixes(post):
            routes.update(f"POST {prefix}{step}" for step in steps)
        # The setup dispatcher uses the final segment, so these also accept an intermediate subpath.
        self.assertEqual(ast.unparse(assigned(methods["handle_installation_request"], "action")),
                         "path.rsplit('/', 1)[-1]")
        routes.add("POST /api/setup/{subpath}/{step}")

        rest = methods["handle_dispatch_rest"]
        for entry in (get, post):
            dispatch_groups = compared_values(entry, "parsed.path.split('/')[1:3]")
            self.assertEqual(dispatch_groups, {"api", "sessions", "waves"})
        resource_regex = ast.literal_eval(assigned(server, "_DISPATCH_RESOURCE").args[0])
        self.assertEqual(resource_regex, r"/api/(sessions|waves)(?:/([A-Za-z0-9_-]+)(?:/(.+))?)?\Z")
        for resource, identifier in (("sessions", "session_id"), ("waves", "wave_id")):
            base = f"/api/{resource}"
            detail = f"{base}/{{{identifier}}}"
            routes.update({f"GET {base}", f"GET {detail}", f"POST {base}"})
            actions = compared_values(methods[f"dispatch_{resource[:-1]}_action"], "action")
            routes.update(f"POST {detail}/{action}" for action in actions)
        routes.update(f"GET /api/sessions/{{session_id}}/{action}" for action in compared_values(rest, "action"))

        websocket_regex = ast.literal_eval(assigned(server, "_DISPATCH_WS_SESSION").args[0])
        self.assertEqual(websocket_regex, r"/ws/sessions/([A-Za-z0-9_-]+)\Z")
        routes.add("WS /ws/sessions/{session_id}")
        routes.update(f"WS {path}" for path in compared_values(methods["handle_dispatch_websocket"], "parsed.path"))

        expected = SNAPSHOT.read_text(encoding="utf-8").splitlines()
        self.maxDiff = None
        self.assertEqual(sorted(routes), expected)
        print(f"API_ROUTES_OK GET={sum(path.startswith('GET ') for path in routes)} "
              f"POST={sum(path.startswith('POST ') for path in routes)} "
              f"WS={sum(path.startswith('WS ') for path in routes)} total={len(routes)}")


if __name__ == "__main__":
    unittest.main()
