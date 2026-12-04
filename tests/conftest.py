import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--run-nightly",
        action="store_true",
        default=False,
        help="运行夜间长跑测试（百万级命令差分等）",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--run-nightly"):
        return
    skip = pytest.mark.skip(reason="夜间测试，用 --run-nightly 启用")
    for item in items:
        if "nightly" in item.keywords:
            item.add_marker(skip)
