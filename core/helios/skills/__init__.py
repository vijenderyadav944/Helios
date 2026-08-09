"""Skills — the concrete things Helios can do, each bound to a gated capability.

Importing this package registers every built-in skill. Nothing here is reachable
except through `registry.run`, which routes the call through the permission engine.
"""

from helios.skills import desktop as _desktop  # noqa: F401  (registers on import)
from helios.skills import dev as _dev  # noqa: F401
from helios.skills import files as _files  # noqa: F401
from helios.skills import input as _input  # noqa: F401
from helios.skills import interaction as _interaction  # noqa: F401
from helios.skills import memory as _memory  # noqa: F401
from helios.skills import phone as _phone  # noqa: F401
from helios.skills import recipes as _recipes  # noqa: F401
from helios.skills import planning as _planning  # noqa: F401
from helios.skills import screen as _screen  # noqa: F401
from helios.skills import security as _security  # noqa: F401
from helios.skills import system as _system  # noqa: F401
from helios.skills.registry import Skill, SkillError, SkillRegistry, skill
from helios.skills.registry import registry as skill_registry

# Convention, learned the hard way three times over: a package __init__ must never
# re-export a singleton under the same name as one of its submodules. Exporting the
# instance as `registry` would make `helios.skills.registry` resolve to the object,
# so anything importing the module would silently get the instance instead.
# See also `model_router` in helios.providers and `audit_log` in helios.permissions.

__all__ = ["Skill", "SkillError", "SkillRegistry", "skill", "skill_registry"]
