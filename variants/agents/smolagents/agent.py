import concurrent.futures
import json
import time
import traceback

import bridge
import smolagents.agents
from pyodide.ffi import run_sync
from smolagents import ApiModel, ChatMessage, LogLevel, Tool, ToolCallingAgent
from smolagents.agents import ToolOutput
from smolagents.memory import ActionStep
from smolagents.monitoring import TokenUsage

REASONING_KEYS = ("reasoning_content", "reasoning")


class InOrder(concurrent.futures.Executor):
    def __init__(self, *args, **kwargs):
        pass

    def submit(self, fn, *args, **kwargs):
        future = concurrent.futures.Future()
        try:
            future.set_result(fn(*args, **kwargs))
        except BaseException as error:
            future.set_exception(error)
        return future


smolagents.agents.ThreadPoolExecutor = InOrder

trace = []


def now():
    return int(time.time() * 1000)


def text(value):
    return [{"type": "text", "text": value}] if value else []


def assistant(message):
    content = []
    for key in REASONING_KEYS:
        if message.get(key):
            content.append({"type": "thinking", "thinking": message[key], "thinkingSignature": key})
    content += text(message.get("content"))
    calls = message.get("tool_calls") or []
    for call in calls:
        arguments = call["function"].get("arguments") or "{}"
        try:
            parsed = json.loads(arguments) if isinstance(arguments, str) else arguments
        except ValueError:
            parsed = {"_raw": arguments}
        if call["function"]["name"] == "final_answer":
            answer = parsed.get("answer") if isinstance(parsed, dict) else parsed
            content += text(answer if isinstance(answer, str) else json.dumps(answer))
        else:
            content.append(
                {"type": "toolCall", "id": call["id"], "name": call["function"]["name"], "arguments": parsed}
            )
    pending = any(c["type"] == "toolCall" for c in content)
    return {
        "role": "assistant",
        "content": content,
        "stopReason": "toolUse" if pending else "stop",
        "timestamp": now(),
    }


class BridgeModel(ApiModel):
    def generate(self, messages, stop_sequences=None, response_format=None, tools_to_call_from=None, **kwargs):
        completion_kwargs = self._prepare_completion_kwargs(
            messages=messages,
            stop_sequences=stop_sequences,
            response_format=response_format,
            tools_to_call_from=tools_to_call_from,
            model=self.model_id,
            custom_role_conversions=self.custom_role_conversions,
            convert_images_to_image_urls=True,
            **kwargs,
        )
        reply = json.loads(run_sync(bridge.complete(json.dumps(completion_kwargs, default=str))))
        if reply.get("error"):
            trace.append(
                {
                    "role": "assistant",
                    "content": [],
                    "stopReason": "error",
                    "errorMessage": reply["error"],
                    "timestamp": now(),
                }
            )
            raise RuntimeError(reply["error"])
        message = reply["choices"][0]["message"]
        trace.append(assistant(message))
        usage = reply.get("usage") or {}
        return ChatMessage.from_dict(
            {
                "role": message.get("role") or "assistant",
                "content": message.get("content"),
                "tool_calls": message.get("tool_calls"),
            },
            raw=reply,
            token_usage=TokenUsage(
                input_tokens=usage.get("prompt_tokens") or 0, output_tokens=usage.get("completion_tokens") or 0
            ),
        )


def tool_result(call_id, name, value, error=False):
    trace.append(
        {
            "role": "toolResult",
            "toolCallId": call_id,
            "toolName": name,
            "content": text(value),
            "isError": error,
            "timestamp": now(),
        }
    )


class Agent(ToolCallingAgent):
    def process_tool_calls(self, chat_message, memory_step):
        for item in super().process_tool_calls(chat_message, memory_step):
            if isinstance(item, ToolOutput) and not item.is_final_answer:
                tool_result(item.id, item.tool_call.name, item.observation)
            yield item


def answered_calls():
    return {m["toolCallId"] for m in trace if m["role"] == "toolResult"}


def close_failed_calls(step, agent=None):
    if isinstance(step, ActionStep) and step.error is not None:
        done = answered_calls()
        last = next((m for m in reversed(trace) if m["role"] == "assistant"), None)
        for call in [c for c in (last or {}).get("content", []) if c["type"] == "toolCall"]:
            if call["id"] not in done:
                tool_result(call["id"], call["name"], str(step.error), error=True)


INPUT_TYPES = {"string", "boolean", "integer", "number", "array", "object", "null"}


def types_of(schema):
    kind = schema.get("type")
    found = ["any"]
    if "anyOf" in schema:
        found = [t for member in schema["anyOf"] for t in types_of(member)]
    elif isinstance(kind, str) and kind in INPUT_TYPES:
        found = [kind]
    elif isinstance(kind, list):
        found = [t if t in INPUT_TYPES else "any" for t in kind]
    return found


def inputs(parameters):
    required = set(parameters.get("required") or [])
    out = {}
    for name, schema in (parameters.get("properties") or {}).items():
        spec = {k: v for k, v in schema.items() if k != "anyOf"}
        found = list(dict.fromkeys(types_of(schema)))
        if "null" in found or name not in required:
            spec["nullable"] = True
        found = [t for t in found if t != "null"]
        if "any" in found or not found:
            spec["type"] = "any"
        else:
            spec["type"] = found[0] if len(found) == 1 else found
        spec["description"] = spec.get("description") or name
        out[name] = spec
    return out


def make_tool(spec):
    class GalaxyTool(Tool):
        name = spec["name"]
        description = spec["description"]
        output_type = "string"
        skip_forward_signature_validation = True

        def forward(self, **kwargs):
            given = {k: v for k, v in kwargs.items() if v is not None}
            return run_sync(bridge.call(self.name, json.dumps(given)))

    GalaxyTool.inputs = inputs(spec["parameters"])
    return GalaxyTool()


agent = None


def open_session(tools_json, model_id, instructions, max_steps):
    global agent
    model = BridgeModel(model_id=model_id, client=object())
    agent = Agent(
        tools=[make_tool(spec) for spec in json.loads(tools_json)],
        model=model,
        instructions=instructions or None,
        max_steps=max_steps,
        verbosity_level=LogLevel.OFF,
        step_callbacks=[close_failed_calls],
    )


def turn(task, first):
    start = len(trace)
    trace.append({"role": "user", "content": text(task), "timestamp": now()})
    status = {"status": "answered"}
    try:
        result = agent.run(task, reset=first, return_full_result=True)
        if result.state == "max_steps_error":
            status = {"status": "unanswered", "reason": "turn_limit"}
    except Exception as error:
        traceback.print_exc()
        status = {"status": "unanswered", "reason": "error", "message": str(error)}
    return json.dumps({**status, "messages": trace[start:]})


def system_prompt():
    return agent.system_prompt
