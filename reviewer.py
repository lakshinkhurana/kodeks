from dotenv import load_dotenv
import os
from fastapi import FastAPI, Request
import requests

load_dotenv()

key = os.getenv("AI_AGENT_KEY")
app=FastAPI()
prompt=''''''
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



