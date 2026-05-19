from dotenv import load_dotenv
import os
from fastapi import HTTPException
import requests
from core.github_api import fetch_pr_diff
load_dotenv()

API_KEY= os.getenv("AI_AGENT_KEY")

prompt='''
You are a senior software engineer performing a code review.
Analyze the provided code diff. Look for:
- Bugs and logical errors
- Security vulnerabilities
- Performance issues
- Code quality and maintainability improvements

Be specific and reference line numbers where applicable. Provide actionable feedback.

You must respond ONLY in valid JSON format matching this schema:
[
  {
    "file": "path/to/file.py",
    "line": 42,
    "comment": "Your review comment here"
  }
]

PR DIFF:

'''

#TO DO : diff is done , finish reviewer.py and send to llm now , edit prompt and test
data=''

def verifyDiff(token: str, owner: str, repo: str, pr_number: int):
    try:
        pr_diff=fetch_pr_diff(token,owner,repo,pr_number)
        if not pr_diff or not pr_diff.strip():
            return "no diff to be evaluated"

        final_prompt=prompt+pr_diff
        return final_prompt
    except Exception as e:
        print("Unknown Error",e)        

URL = os.getenv("URL")

def sendRequest(token: str, owner: str, repo: str, pr_number: int):

    final_prompt = verifyDiff(token, owner, repo, pr_number)

    if final_prompt is None:
        return {
            "error": "No Diff to be evaluated"
        }

    headers = {
        "Content-Type": "application/json"
    }

    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": final_prompt
                    }
                ]
            }
        ]
    }

    try:

        response = requests.post(
            f"{URL}?key={API_KEY}",
            headers=headers,
            json=payload,
            timeout=30
        )

        print(response.status_code)
        print(response.text)

        resp_code = response.status_code

        if resp_code >= 400:
            raise HTTPException(
                status_code=resp_code,
                detail=f"Error Code : {resp_code}\nServer Response : {response.text}"
            )

        result = response.json()

        return {
            "response": result["candidates"][0]["content"]["parts"][0]["text"]
        }

    except Exception as e:
        return {
            "error": str(e)
        }


