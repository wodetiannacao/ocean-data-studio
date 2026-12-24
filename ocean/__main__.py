import uvicorn,os
from .server import create_app
if __name__=='__main__':uvicorn.run(create_app(),host=os.getenv('OCEAN_BIND','127.0.0.1'),port=int(os.getenv('OCEAN_PORT','8765')),access_log=False)
