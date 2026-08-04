#!/usr/bin/env python3
"""Get camera RTSP URI via ONVIF"""
import requests
import xml.etree.ElementTree as ET

HOST = "192.168.1.169"
USER = "admin"
PASSWORD = "YOUR_PASSWORD"

# Step 1: GetDeviceInformation — verify auth
print("=== ONVIF GetDeviceInformation ===")
SOAP = '''<?xml version="1.0" encoding="UTF-8"?>
<Envelope xmlns="http://www.w3.org/2003/05/soap-envelope">
  <Body>
    <GetDeviceInformation xmlns="http://www.onvif.org/ver10/device/wsdl"/>
  </Body>
</Envelope>'''

r = requests.post(
    f"http://{HOST}/onvif/device_service",
    data=SOAP,
    headers={"Content-Type": "application/soap+xml;charset=UTF-8"},
    auth=requests.auth.HTTPDigestAuth(USER, PASSWORD),
    timeout=5
)
print(f"HTTP Status: {r.status_code}")
if r.status_code == 200:
    print(f"Body: {r.text[:500]}")
else:
    print(f"Body: {r.text[:200]}")

# Step 2: GetStreamUri
print()
print("=== ONVIF GetStreamUri ===")
PROFILE_TOKEN = "Profile_1"

SOAP_STREAM = '''<?xml version="1.0" encoding="UTF-8"?>
<Envelope xmlns="http://www.w3.org/2003/05/soap-envelope"><Body>
<GetStreamUri xmlns="http://www.onvif.org/ver10/media/wsdl">
  <StreamSetup>
    <Stream xmlns="http://www.onvif.org/ver10/schema">RTP-Unicast</Stream>
    <Transport xmlns="http://www.onvif.org/ver10/schema">
      <Protocol>RTSP</Protocol>
    </Transport>
  </StreamSetup>
  <ProfileToken>''' + PROFILE_TOKEN + '''</ProfileToken>
</GetStreamUri>
</Body></Envelope>'''

r = requests.post(
    f"http://{HOST}/onvif/device_service",
    data=SOAP_STREAM,
    headers={"Content-Type": "application/soap+xml;charset=UTF-8"},
    auth=requests.auth.HTTPDigestAuth(USER, PASSWORD),
    timeout=5
)
print(f"HTTP {r.status_code}")
print(f"Body: {r.text[:1500]}")

if r.status_code == 200 and "Uri" in r.text:
    root = ET.fromstring(r.text)
    for elem in root.iter():
        if elem.tag.endswith("Uri"):
            uri = elem.text
            print(f"\nCamera RTSP URI: {uri}")
