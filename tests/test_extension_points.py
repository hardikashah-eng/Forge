"""Features plug in through discovered modules instead of editing shared files."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from forge import cli, commands, mcp_tools
from tests.test_compliance import _commit, _repo

PLUGIN = """
def add_parsers(sub):
    p = sub.add_parser("hello-plugin")
    p.add_argument("--name", default="world")

def run(args):
    if args.command != "hello-plugin":
        return None
    print(f"hello {args.name}")
    return 0

def add_score_options(parser):
    parser.add_argument("--shout", action="store_true")

def before_score(args):
    args.seen_before = True

def score_extras(args, card):
    return "\\nPLUGIN SECTION\\n" if args.shout and args.seen_before else ""
"""

TOOL = """
TOOLS = ("hello_tool",)

def register(server):
    @server.tool()
    def hello_tool() -> dict:
        return {"hello": True}
"""


@pytest.fixture
def plugins(tmp_path: Path) -> Iterator[None]:
    (tmp_path / "cmd").mkdir()
    (tmp_path / "cmd" / "zz_hello.py").write_text(PLUGIN, encoding="utf-8")
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "zz_hello.py").write_text(TOOL, encoding="utf-8")
    commands.__path__.append(str(tmp_path / "cmd"))
    mcp_tools.__path__.append(str(tmp_path / "tools"))
    commands.modules.cache_clear()
    mcp_tools.modules.cache_clear()
    yield
    commands.__path__.remove(str(tmp_path / "cmd"))
    mcp_tools.__path__.remove(str(tmp_path / "tools"))
    commands.modules.cache_clear()
    mcp_tools.modules.cache_clear()


def test_a_command_module_adds_a_subcommand_and_score_hooks(
    plugins: None, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["hello-plugin", "--name", "forge"]) == 0
    assert capsys.readouterr().out == "hello forge\n"
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.py": "x = 1\n"}, "base")
    head = _commit(repo, {"a.py": "x = 2\n"}, "head")
    args = ["score", "--repo", str(repo), "--base", base, "--head", head, "--only", "breaks"]
    cli.main([*args, "--shout"])
    assert "PLUGIN SECTION" in capsys.readouterr().out
    cli.main(args)
    assert "PLUGIN SECTION" not in capsys.readouterr().out


def test_an_mcp_tool_module_registers_its_tools(plugins: None) -> None:
    registered: list[str] = []

    class Server:
        def tool(self):  # type: ignore[no-untyped-def]
            def decorate(fn):  # type: ignore[no-untyped-def]
                registered.append(fn.__name__)
                return fn

            return decorate

    mcp_tools.register_all(Server())
    assert "hello_tool" in registered
    assert "hello_tool" in mcp_tools.names()


def test_no_plugins_means_no_effect() -> None:
    assert commands.post_note(None, "t", "pass") == ""  # type: ignore[arg-type]
    assert commands.run(cli._parser().parse_args(["explain", "risk", "--base", "x"])) is None
