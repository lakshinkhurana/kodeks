from dotenv import load_dotenv
import os
from fastapi import FastAPI
import requests

load_dotenv()

key = os.getenv("AI_AGENT_KEY")
app=FastAPI()
prompt='''
You are a senior software engineer performing a code review.
Analyze the provided code diff. Look for:
- Bugs and logical errors
- Security vulnerabilities
- Performance issues
- Code quality and maintainability improvements

Be specific and reference line numbers where applicable. Provide actionable feedback.
'''

#TO DO : diff is done , finish reviewer.py and send to llm now , edit prompt and test
data=''

class Review:
    def __init__(self,key):
        self.key=key

    @app.post("/review")
    def sendRequest(self, key, prompt=prompt, data: dict = data):
        url = os.getenv("URL")

        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

        payload = {
            "model": "gemini-3.1-flash",
            "messages": [{"role": "user", "content": prompt}],
        }

        response = requests.post(url, headers=headers, json=payload)

        result = response.json()

        return {"response": result["choices"][0]["message"]["content"]}



