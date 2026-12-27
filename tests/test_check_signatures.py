import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "tools"))
from check_signatures import check  # noqa: E402

SOURCE = '''\
def f(alpha, beta=1, gamma=None, *args, delta):
    """Do it.

    Parameters
    ----------
    alhpa : int
    beta : int, default 2
    gamma : int, default 3
    delta : int, optional
    epsilon : int
    """


class A:
    """An object.

    Parameters
    ----------
    x : int, default 1
    """

    def __init__(self, x=1):
        pass
'''


def test_findings_point_into_the_file():
    assert sorted(check(SOURCE)) == [
        (4, 5, "undocumented", "*args"),
        (6, 5, "misspelled", "'alhpa' should be 'alpha'"),
        (7, 12, "default", "'beta' defaults to 1, not 2"),
        (8, 13, "sentinel", "'gamma' defaults to None, not 3"),
        (9, 13, "required", "'delta' has no default but is optional"),
        (10, 5, "unknown", "'epsilon' is not a parameter"),
    ]
