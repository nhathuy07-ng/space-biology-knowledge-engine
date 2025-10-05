import fastapi
import uvicorn
from fastapi.staticfiles import StaticFiles
from fastapi.responses import RedirectResponse

from document_analysis import rt as doc_analysis_rt
from explore import rt as explore_rt
from dotenv import load_dotenv
import os
load_dotenv()
app = fastapi.FastAPI()
app.include_router(doc_analysis_rt)
app.include_router(explore_rt)

app.mount("/client/", StaticFiles(directory="client"), name="client")

@app.get("/")
def redir_to_dashboard():
    return RedirectResponse("/client/index.html")

if __name__ == "__main__":
    if not os.path.exists("./tmp"):
        os.mkdir("./tmp")
    uvicorn.run("main:app", host="0.0.0.0", port="7860")