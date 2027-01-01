import os
from http.client import HTTPConnection

connection = HTTPConnection("127.0.0.1", 8000, timeout=4)
connection.request("GET", "/ready/", headers={"Host": os.environ["WAYLINE_HOSTS"].split(",")[0]})
raise SystemExit(0 if connection.getresponse().status == 200 else 1)
