import tempfile
import unittest

from desktop_media import image_devices
from remote_host import Jobs


class RemoteTests(unittest.TestCase):
    def test_four_controllers_retry_restart_and_read(self):
        with tempfile.TemporaryDirectory() as d:
            jobs=Jobs(d)
            keys=[]
            for peer in ["iphone1","iphone2","tab1","tab2"]:
                body={"action":"chat","prompt":"질문","key":"request-123"}
                key=jobs.submit(peer,body)
                self.assertEqual(jobs.submit(peer,body),key)
                keys.append(key)
            self.assertEqual(len(set(keys)),4)
            jobs.update(keys[0],"완료","답"*15000)
            jobs.update(keys[1],"실행 중")
            jobs.db.close()
            jobs=Jobs(d)
            self.assertTrue(jobs.detail(keys[0],0)["more"])
            self.assertEqual(len(jobs.detail(keys[0],12000)["text"]),3000)
            self.assertEqual(jobs.detail(keys[1],0)["state"],"중단")
            self.assertEqual(jobs.detail(keys[2],0)["state"],"대기")
            jobs.db.close()

    def test_seven_device_image_assignment(self):
        eps=[f"127.0.0.1:{4100+i}" for i in range(6)]
        listing="Vulkan0\tWindows\n"+"\n".join(f"RPC{i}\t{ip}" for i,ip in enumerate(eps))
        self.assertEqual(image_devices(listing,eps),
                         "diffusion=Vulkan0&RPC2&RPC3&RPC4&RPC5,te=RPC0,vae=RPC1")
