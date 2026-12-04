"""为当前平台选择任务执行后端。"""

from .system import WINDOWS
from .task_run import RunView as RunView

if WINDOWS:
    from .process_windows import TaskRun as TaskRun
    from .process_windows import command_line as command_line
    from .process_windows import prepare_external_programs as prepare_external_programs
else:
    from .process_posix import TaskRun as TaskRun
    from .process_posix import command_line as command_line

    def prepare_external_programs():
        pass
