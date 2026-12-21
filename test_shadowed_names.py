"""A function that gives a local the same name as one of its module's own functions, and calls that function
before the local is set, crashes every time it runs (UnboundLocalError). That broke every write of the USB's older
rekordbox library on Dec 21 (rekordbox_pdb.sync: `ids`), so it is checked here for every module of the app."""
import ast
import glob
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def scope_names(fn):
    """(name, line, stored?) for every name in fn's own scope (nested functions, lambdas, classes and
    comprehensions have scopes of their own and are left out)."""
    out = []

    def walk(node):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef, ast.ListComp,
                                  ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                for d in getattr(child, "decorator_list", []):
                    walk(d)
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out.append((child.name, child.lineno, True))
                continue
            if isinstance(child, ast.Name):
                out.append((child.id, child.lineno, isinstance(child.ctx, (ast.Store, ast.Del))))
            walk(child)
    for stmt in fn.body:
        walk(ast.Module(body=[stmt], type_ignores=[]))
    return out


class ShadowedNames(unittest.TestCase):
    def test_no_local_hides_a_module_function_it_calls_first(self):
        bad = []
        for file in sorted(glob.glob(os.path.join(HERE, "*.py"))):
            with open(file, encoding="utf-8") as f:
                tree = ast.parse(f.read(), file)
            top = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
            for fn in ast.walk(tree):
                if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                names = scope_names(fn)
                declared = {n for s in ast.walk(fn) if isinstance(s, (ast.Global, ast.Nonlocal)) for n in s.names}
                for name in top - declared:
                    stores = [ln for n, ln, st in names if n == name and st]
                    loads = [ln for n, ln, st in names if n == name and not st]
                    if stores and loads and min(loads) < min(stores):
                        bad.append(f"{os.path.basename(file)}:{min(loads)} {fn.name}() calls {name}() but sets a "
                                   f"local {name} at line {min(stores)}")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
