import uvicorn


def main() -> None:
    uvicorn.run(
        "konekogate.main:create_app", factory=True, host="127.0.0.1", port=8000, access_log=False
    )
