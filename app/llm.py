
import os
from openai import OpenAI


def get_client():
    return OpenAI(
        api_key=os.environ["LLM_API_KEY"],
        base_url=os.environ["LLM_BASE_URL"]
    )


def ask_llm(prompt):
    client = get_client()

    response = client.chat.completions.create(
        model=os.environ["LLM_MODEL"],
        messages=[
            {
                "role": "user",
                "content": prompt
            }
        ]
    )

    return response.choices[0].message.content


if __name__ == "__main__":
    result = ask_llm(
        "Explain precision fermentation in two sentences."
    )

    print(result)
