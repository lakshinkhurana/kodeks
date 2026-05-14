from dotenv import load_dotenv
import os
from fastapi import FastAPI, Request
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
data=''

class Review:
    def __init__(self,key):
        self.key=key

    @app.post("/review")
    def sendRequest(self,key,prompt=prompt,data:dict=data):
        text=data.get("text")
        return {
            "message":"Information Recieved",
            "recieved_text":text
        }



