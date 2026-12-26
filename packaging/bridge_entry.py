import sys

from fluent_ai.desktop_bridge import main


def check_openai_sdk() -> None:
    # Bridge commands import the SDK lazily, so the build smoke checks the bundled closure here.
    from openai import OpenAI

    OpenAI(api_key="build-smoke")
    print("OpenAI SDK import ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check-openai-sdk"]:
        check_openai_sdk()
    else:
        main()
