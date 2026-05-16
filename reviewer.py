from dotenv import load_dotenv
import os
from fastapi import FastAPI , HTTPException
import requests
from core.github_api import fetch_pr_diff
load_dotenv()

API_KEY= os.getenv("AI_AGENT_KEY")
app=FastAPI()
prompt='''
You are a senior software engineer performing a code review.
Analyze the provided code diff. Look for:
- Bugs and logical errors
- Security vulnerabilities
- Performance issues
- Code quality and maintainability improvements

Be specific and reference line numbers where applicable. Provide actionable feedback.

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

@app.post("/review")
def sendRequest(token: str, owner: str, repo: str, pr_number: int):

    final_prompt = verifyDiff(token, owner, repo, pr_number)

    if final_prompt is None:
        return {
            "error": "No Diff to be evaluated"
        }

    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json"
    }

    payload = {
        "model": "gemini-3.1-flash",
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
            URL,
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


