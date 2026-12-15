Known pictures for Eva's operator (core/locate.py, find_image).

Put a small PNG cut from a real screenshot here, named for what it shows (for example `white-knight.png`,
`settings-gear.png`). Eva's vision prompt lists the names, and when the model answers
`"find_image": "white-knight"` the PC finds it on the screen by OpenCV template matching (no model call)
and presses its middle. Cut each picture at the size it shows on screen: template matching does not scale.
