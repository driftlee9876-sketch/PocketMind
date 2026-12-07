import http.server
import json
import queue
import threading
import unittest
from desktop_chat import Completion


class ChatTest(unittest.TestCase):
    def test_receives_two_streamed_chunks(self):
        class Local(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                self.send_response(200)
                self.end_headers()
                for text in ('first',' second'):
                    self.wfile.write(('data: {"choices":[{"delta":{"content":"'+text+'"}}]}\n\n').encode())
                self.wfile.write(b'data: [DONE]\n\n')
            def log_message(self,*args): pass
        with http.server.HTTPServer(('127.0.0.1',0),Local) as server:
            thread=threading.Thread(target=server.handle_request)
            thread.start()
            events=queue.Queue()
            request=Completion(server.server_port)
            request.run("test",[{"role":"user","content":"hello"}],events)
            thread.join()
            self.assertEqual([(op,data) for _,op,data in list(events.queue)],[("text","first"),("text"," second"),("end","")])

    def test_remote_history_retries_without_dropping_the_pending_prompt(self):
        received=[]
        class Local(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                received.append(body["messages"])
                if len(received)==1:
                    self.send_error(400,"context window exceeded")
                else:
                    self.send_response(200);self.end_headers()
                    self.wfile.write(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')
            def log_message(self,*args): pass
        with http.server.HTTPServer(("127.0.0.1",0),Local) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                messages=[{"role":r,"content":c} for r,c in (("user","old"),("assistant","answer"),("user","new"))]
                events=queue.Queue()
                Completion(server.server_port).run("test",messages,events,remote=True)
                self.assertEqual(received,[messages,messages[-1:]])
                self.assertEqual([op for _,op,_ in events.queue],["text","end"])
            finally:
                server.shutdown();thread.join()
