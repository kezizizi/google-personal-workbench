"""工作台工具注册表（ADR 0023）：每个工具只定义一次——名称、说明、参数结构、所需授权范围、处理函数。

内置助手、MCP 服务器和内部工具命令都从这张表取工具、用同一个校验器检查参数、按同一套授权范围放行。
本模块不导入存储或配置，所以 MCP 服务器和内部工具命令可以在工作台未运行时离线列出工具。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Tuple

# 授权范围：派单授权令牌带 dispatch:*；内置助手带 assistant。
SCOPE_READ = "dispatch:read"
SCOPE_WRITE = "dispatch:write"
SCOPE_CONTROL = "dispatch:control"
SCOPE_ASSISTANT = "assistant"
# 主导助手专属：启动分工与查询分工结果（ADR 0022）。分工助手的授权不带这个范围，所以无法嵌套启动分工。
SCOPE_LEAD = "dispatch:lead"
DISPATCH_SCOPES = (SCOPE_READ, SCOPE_WRITE, SCOPE_CONTROL)
# 手动会话：用户自己在助手里开的会话，凭"助手连接"安装时生成的长期令牌调用（ADR 0039）。
# 只含只读、只进收件箱的写入和提问；没有 dispatch:lead，也没有 end_dispatch。每个与卡片有关的工具都要显式 card_id。
SCOPE_MANUAL = "manual"
CARD_ID_DESCRIPTION = "要操作的行动卡编号（可先用 list_cards 查看）。"

CALL_ID_LIMIT = 80


class ToolError(Exception):
    """工具调用被拒绝或失败。code 给程序看，str(exc) 给人看，status 对应 HTTP 状态。"""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class ToolContext:
    """一次工具调用的调用者：拥有哪些授权范围；派单调用还带着授权内容。"""

    scopes: FrozenSet[str]
    grant: Any = None
    question: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: Dict[str, Any]
    scopes: Tuple[str, ...]
    handler: Callable[[ToolContext, Dict[str, Any]], Any]
    writes: bool = False
    # 手动会话没有派单绑定的卡片，调用方必须显式给出 card_id（只对持有 SCOPE_MANUAL 的调用者列出）。
    card_bound: bool = False


# 同名工具可以有几个版本，各面向不同的授权范围（例如内置助手与手动会话各有自己的 list_cards）。
_TOOLS: Dict[str, List[Tool]] = {}
_TYPES = {"string": str, "boolean": bool, "array": list, "object": dict, "integer": int, "number": (int, float)}


def register(tool: Tool) -> Tool:
    variants = _TOOLS.setdefault(tool.name, [])
    for index, existing in enumerate(variants):
        if set(existing.scopes) == set(tool.scopes):
            variants[index] = tool
            break
    else:
        variants.append(tool)
    return tool


def get(name: str, scopes: Optional[Iterable[str]] = None) -> Optional[Tool]:
    """按名称取工具；给了 scopes 就取调用者能用的那个版本，没给取最先登记的版本。"""
    _load_builtin()
    variants = _TOOLS.get(name, [])
    if scopes is None:
        return variants[0] if variants else None
    held = set(scopes)
    return next((tool for tool in variants if held & set(tool.scopes)), None)


def tools_for(scopes: Iterable[str]) -> List[Tool]:
    """调用者拥有的授权范围能用到的全部工具，按注册顺序。"""
    _load_builtin()
    held = set(scopes)
    return [tool for variants in _TOOLS.values() for tool in variants if held & set(tool.scopes)]


def object_schema(properties: Dict[str, Any], required: Iterable[str] = ()) -> Dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def validate(schema: Dict[str, Any], value: Any, path: str = "参数") -> None:
    """极简 JSON Schema 校验（type、required、enum、additionalProperties、items、长度）；不合法抛 ToolError。"""
    kind = schema.get("type")
    if kind:
        expected = _TYPES[kind]
        # bool 是 int 的子类，必须单独排除。
        if not isinstance(value, expected) or (kind in {"integer", "number"} and isinstance(value, bool)):
            raise ToolError("invalid_arguments", f"{path} 的类型应为 {kind}")
    if "enum" in schema and value not in schema["enum"]:
        raise ToolError("invalid_arguments", f"{path} 必须是 {'、'.join(map(str, schema['enum']))} 之一")
    if isinstance(value, str):
        if len(value) > schema.get("maxLength", 20000):
            raise ToolError("invalid_arguments", f"{path} 太长")
        if len(value) < schema.get("minLength", 0):
            raise ToolError("invalid_arguments", f"{path} 不能为空")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"] or "maximum" in schema and value > schema["maximum"]:
            raise ToolError("invalid_arguments", f"{path} 超出范围")
    if isinstance(value, list):
        if len(value) > schema.get("maxItems", 200):
            raise ToolError("invalid_arguments", f"{path} 条目太多")
        for index, item in enumerate(value):
            if "items" in schema:
                validate(schema["items"], item, f"{path}[{index}]")
    if isinstance(value, dict) and kind == "object":
        properties = schema.get("properties", {})
        missing = [key for key in schema.get("required", []) if key not in value]
        if missing:
            raise ToolError("invalid_arguments", f"缺少参数：{'、'.join(missing)}")
        if schema.get("additionalProperties") is False:
            unknown = sorted(set(value) - set(properties))
            if unknown:
                raise ToolError("invalid_arguments", f"不支持的参数：{'、'.join(unknown)}")
        for key, item in value.items():
            if key in properties:
                validate(properties[key], item, key if path == "参数" else f"{path}.{key}")


def call(name: str, arguments: Any, ctx: ToolContext) -> Any:
    """校验授权范围与参数后执行；这是三个入口共用的唯一执行点。"""
    tool = get(name, ctx.scopes)
    if tool is None:
        # 没有授权的工具和不存在的工具对调用者表现一致，不泄露工具表。
        raise ToolError("unknown_tool", f"没有这个工具：{name}", 404)
    if arguments is None:
        arguments = {}
    validate(tool.schema, arguments)
    return tool.handler(ctx, arguments)


def mcp_tool_list(scopes: Iterable[str] = DISPATCH_SCOPES) -> List[Dict[str, Any]]:
    """MCP tools/list 与内部工具命令使用的工具描述；写类工具多一个可选的 call_id（重试幂等）。"""
    listed = []
    held = set(scopes)
    for tool in tools_for(held):
        schema = copy.deepcopy(tool.schema)
        if SCOPE_MANUAL in held and tool.card_bound:
            schema["properties"]["card_id"] = {"type": "string", "minLength": 1, "maxLength": 80,
                                               "description": CARD_ID_DESCRIPTION}
            schema["required"] = ["card_id", *schema.get("required", [])]
        if tool.writes:
            schema["properties"]["call_id"] = {
                "type": "string", "maxLength": CALL_ID_LIMIT,
                "description": "调用编号。重试同一个调用时带上相同编号，工作台只会生效一次。"}
        listed.append({"name": tool.name, "description": tool.description, "inputSchema": schema})
    return listed


def chat_tool_list(scopes: Iterable[str]) -> List[Dict[str, Any]]:
    """OpenAI 兼容的 function 工具描述，给内置助手的模型用。"""
    return [{"type": "function", "function": {"name": tool.name, "description": tool.description,
                                              "parameters": copy.deepcopy(tool.schema)}}
            for tool in tools_for(scopes)]


def split_call_id(arguments: Any) -> Tuple[Dict[str, Any], str]:
    """把写类工具参数里的 call_id 拆出来。"""
    if not isinstance(arguments, dict):
        return {}, ""
    rest = dict(arguments)
    call_id = rest.pop("call_id", "")
    if not isinstance(call_id, str):
        raise ToolError("invalid_arguments", "call_id 必须是文字")
    return rest, call_id.strip()


_loaded = False


def _load_builtin() -> None:
    """首次使用时注册派单工具；处理函数在 dispatch_tools 里，调用时才导入存储。"""
    global _loaded
    if not _loaded:
        _loaded = True
        import dispatch_tools  # noqa: F401  注册副作用
