import asyncio
import json

import httpx
from openai import AsyncOpenAI

from incident_api.investigation.models import Interpretation, Usage
from incident_api.investigation.responses import ResponsesModel


def test_responses_token_preflight_matches_structured_generation() -> None:
    requests = []

    def reply(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests.append(body)
        if request.url.path == "/v1/responses/input_tokens":
            return httpx.Response(
                200, json={"object": "response.input_tokens", "input_tokens": 80}
            )
        assert request.url.path == "/v1/responses"
        return httpx.Response(
            200,
            json={
                "id": "resp_fixture",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "text": json.dumps(
                                    {
                                        "objective": "Check latency",
                                        "hypotheses": ["Payment delay"],
                                    }
                                ),
                            }
                        ],
                    }
                ],
                "usage": {
                    "input_tokens": 80,
                    "output_tokens": 17,
                    "total_tokens": 97,
                    "input_tokens_details": {"cached_tokens": 0},
                    "output_tokens_details": {"reasoning_tokens": 0},
                },
            },
        )

    async def run() -> None:
        transport = httpx.MockTransport(reply)
        async with AsyncOpenAI(
            api_key="offline-test-placeholder",
            base_url="https://api.example.invalid/v1",
            http_client=httpx.AsyncClient(transport=transport),
        ) as client:
            model = ResponsesModel(client, "configured-model")
            assert await model.count("fixture", Interpretation) == 80
            response = await model.generate("fixture", Interpretation, 64)
            assert response.usage == Usage(input_tokens=80, output_tokens=17)
            assert (
                Interpretation.model_validate_json(response.text).objective
                == "Check latency"
            )

    asyncio.run(run())
    count, generation = requests
    assert generation == {**count, "max_output_tokens": 64, "store": False}
    assert count["model"] == "configured-model"
    schema = count["text"]["format"]
    assert schema["strict"]
    assert schema["schema"]["additionalProperties"] is False
    assert sorted(schema["schema"]["required"]) == ["hypotheses", "objective"]
