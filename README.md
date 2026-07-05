## hi flib

so like connect your phone to your computer and like enable adb debugging and stuff, then like install developer tools fron android on your computer, just look it up youll learn quick

first install python 3.10+ so like hgiher than 3.10 or msthn (i used python 3.12),  
```
python -m venv venv

venv\Scripts\python.exe -m pip install -r requirements.txt
```
take a screenshot of the game playin:

`.\venv\Scripts\python.exe adb_capture.py`

takes that screenshot and like does stuff with boxes, youll learn quick on how to use it:

`.\venv\Scripts\python.exe regions.py test_capture_class.png`


then run this to start:
```
.\venv\Scripts\python.exe main.py
```

gotta wait while it downloads the cards, dont owrry its only like 250 mb