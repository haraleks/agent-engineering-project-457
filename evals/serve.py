"""HTTP-адаптер агента вместе с операциями измерителя: grade, suite, compare, judge и calibrate.

Операции добавляются снаружи, поэтому код базовой версии агента остаётся прежним.
"""

from incident_agent.process import handle_termination
from incident_agent.server import OPERATIONS, serve

from .calibrate import calibrate
from .compare import compare
from .grade import grade
from .judge import judge
from .suite import suite

OPERATIONS.update(
    {
        "grade": lambda body: grade(body.get("run"), body.get("label")),
        "judge": lambda body: judge(body.get("run"), body.get("model")),
        "suite": suite,
        "compare": lambda body: compare(body.get("left"), body.get("right")),
        "calibrate": lambda body: calibrate(body.get("rows")),
    }
)


if __name__ == "__main__":
    handle_termination()
    serve()
