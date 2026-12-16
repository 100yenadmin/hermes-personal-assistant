# Vendored icalendar

Source: PyPI wheel icalendar 6.3.2 (BSD-2-Clause). Wheel tests were excluded.

- `timezone/pytz.py` and `timezone/equivalent_timezone_ids.py` are
  pytz-only, never imported by PA; icalendar's default zoneinfo backend is used.
  They are byte-identical to the wheel, so `timezone/pytz.py:10` keeps its absolute
  `from icalendar import prop`; it runs only through `use_pytz()`, which PA never calls.
  Both files are unchanged.
- `backports.zoneinfo` is the upstream optional fallback when the standard
  library's `zoneinfo` cannot be imported (`timezone/zoneinfo.py:8–10`).

## Self-import rewrites

Line numbers match the original wheel.

- `__init__.py:1` `from icalendar.alarms import (` → `from .alarms import (`
- `__init__.py:5` `from icalendar.cal import (` → `from .cal import (`
- `__init__.py:18` `from icalendar.enums import CUTYPE, FBTYPE, PARTSTAT, RANGE, RELATED, RELTYPE, ROLE` → `from .enums import CUTYPE, FBTYPE, PARTSTAT, RANGE, RELATED, RELTYPE, ROLE`
- `__init__.py:19` `from icalendar.error import (` → `from .error import (`
- `__init__.py:31` `from icalendar.parser import (` → `from .parser import (`
- `__init__.py:38` `from icalendar.prop import (` → `from .prop import (`
- `__init__.py:64` `from icalendar.timezone import use_pytz, use_zoneinfo` → `from .timezone import use_pytz, use_zoneinfo`
- `alarms.py:19` `from icalendar.cal import Alarm, Event, Todo` → `from .cal import Alarm, Event, Todo`
- `alarms.py:20` `from icalendar.error import (` → `from .error import (`
- `alarms.py:26` `from icalendar.timezone import tzp` → `from .timezone import tzp`
- `alarms.py:27` `from icalendar.tools import is_date, normalize_pytz, to_datetime` → `from .tools import is_date, normalize_pytz, to_datetime`
- `attr.py:8` `from icalendar.error import InvalidCalendar` → `from .error import InvalidCalendar`
- `attr.py:9` `from icalendar.prop import vCategory, vDDDTypes, vRecur, vText` → `from .prop import vCategory, vDDDTypes, vRecur, vText`
- `attr.py:10` `from icalendar.timezone import tzp` → `from .timezone import tzp`
- `attr.py:13` `from icalendar.cal import Component` → `from .cal import Component`
- `cal.py:17` `from icalendar.attr import (` → `from .attr import (`
- `cal.py:30` `from icalendar.caselessdict import CaselessDict` → `from .caselessdict import CaselessDict`
- `cal.py:31` `from icalendar.error import IncompleteComponent, InvalidCalendar` → `from .error import IncompleteComponent, InvalidCalendar`
- `cal.py:32` `from icalendar.parser import Contentline, Contentlines, Parameters, q_join, q_split` → `from .parser import Contentline, Contentlines, Parameters, q_join, q_split`
- `cal.py:33` `from icalendar.parser_tools import DEFAULT_ENCODING` → `from .parser_tools import DEFAULT_ENCODING`
- `cal.py:34` `from icalendar.prop import (` → `from .prop import (`
- `cal.py:43` `from icalendar.timezone import TZP, tzp` → `from .timezone import TZP, tzp`
- `cal.py:44` `from icalendar.tools import is_date, to_datetime` → `from .tools import is_date, to_datetime`
- `cal.py:47` `from icalendar.alarms import Alarms` → `from .alarms import Alarms`
- `cal.py:781` `from icalendar.alarms import Alarms` → `from .alarms import Alarms`
- `cal.py:1096` `from icalendar.alarms import Alarms` → `from .alarms import Alarms`
- `caselessdict.py:1` `from icalendar.parser_tools import to_unicode` → `from .parser_tools import to_unicode`
- `cli.py:9` `from icalendar import Calendar, __version__` → `from . import Calendar, __version__`
- `param.py:14` `from icalendar import enums` → `from . import enums`
- `param.py:19` `from icalendar.parser import Parameters` → `from .parser import Parameters`
- `parser.py:11` `from icalendar.caselessdict import CaselessDict` → `from .caselessdict import CaselessDict`
- `parser.py:12` `from icalendar.parser_tools import DEFAULT_ENCODING, ICAL_TYPE` → `from .parser_tools import DEFAULT_ENCODING, ICAL_TYPE`
- `parser.py:13` `from icalendar.parser_tools import SEQUENCE_TYPES` → `from .parser_tools import SEQUENCE_TYPES`
- `parser.py:14` `from icalendar.parser_tools import to_unicode` → `from .parser_tools import to_unicode`
- `parser.py:368` `from icalendar.prop import vText` → `from .prop import vText`
- `prop.py:53` `from icalendar.caselessdict import CaselessDict` → `from .caselessdict import CaselessDict`
- `prop.py:54` `from icalendar.enums import Enum` → `from .enums import Enum`
- `prop.py:55` `from icalendar.parser import Parameters, escape_char, unescape_char` → `from .parser import Parameters, escape_char, unescape_char`
- `prop.py:56` `from icalendar.parser_tools import (` → `from .parser_tools import (`
- `prop.py:184` `from icalendar.param import ALTREP, LANGUAGE, RELTYPE` → `from .param import ALTREP, LANGUAGE, RELTYPE`
- `prop.py:259` `from icalendar.param import (` → `from .param import (`
- `prop.py:512` `from icalendar.param import RANGE, RELATED, TZID` → `from .param import RANGE, RELATED, TZID`
- `prop.py:1009` `from icalendar.param import FBTYPE` → `from .param import FBTYPE`
- `timezone/provider.py:13` `from icalendar import prop` → `from .. import prop`
- `timezone/tzid.py:16` `from icalendar.timezone import equivalent_timezone_ids_result` → `from . import equivalent_timezone_ids_result`
- `timezone/tzp.py:5` `from icalendar.tools import to_datetime` → `from ..tools import to_datetime`
- `timezone/tzp.py:14` `from icalendar import cal, prop` → `from .. import cal, prop`
- `timezone/zoneinfo.py:5` `from icalendar.tools import is_date, to_datetime` → `from ..tools import is_date, to_datetime`
- `timezone/zoneinfo.py:25` `from icalendar import cal, prop` → `from .. import cal, prop`
- `timezone/zoneinfo.py:26` `from icalendar.prop import vDDDTypes` → `from ..prop import vDDDTypes`
- `tools.py:10` `from icalendar.parser_tools import to_unicode` → `from .parser_tools import to_unicode`
- `tools.py:54` `from icalendar.prop import vDatetime, vText` → `from .prop import vDatetime, vText`
