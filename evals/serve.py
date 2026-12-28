"""HTTP-адаптер агента вместе с операциями измерителя: grade, suite, judge и calibrate.

Операции добавляются снаружи, поэтому код базовой версии агента остаётся прежним.
"""

from incident_agent.process import handle_termination
from incident_agent.server import OPERATIONS, serve

from .calibrate import calibrate
from .grade import grade
from .judge import judge
from .suite import suite

OPERATIONS.update(
    {
        "grade": lambda body: grade(body.get("run"), body.get("label")),
        "judge": lambda body: judge(body.get("run"), body.get("model")),
        "suite": suite,
        "calibrate": lambda body: calibrate(body.get("rows")),
    }
)


if __name__ == "__main__":
    handle_termination()
    serve()
