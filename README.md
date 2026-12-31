# Robot V1 - 12/25/26
The robot finally works! After lots of annoying wiring and coding mistakes, I finally got the robot to be controlled over wifi. I also created my version of JARVIS from Iron Man, so the 
next step is to get JARVIS controlling the robot. So far, any device on the wifi can control the robot. Here's how I built it. The parts include a raspberry pi pico, esp32s3, half breadboard, full breadboard,  passive buzzer, S8050 transistor, 1k resistor, a camera module for esp32, an L298N motor driver, a 6AA battery pack, a power bank, two gear motors, and jumper wires.
On the robot, there are two micrcontrollers: an esp32-s3 with a camera module, and a raspberry pi pico. If you look at my previous custom_rc_car repo, you will see the original robot I made with my pico. For Christmas, I got an esp32, so I decided to 
put it to use to upgrade my robot. The wiring isn't as complicated as you might think. Lets start with the pico. Push the pico into the half breadboard. Then, take six male-to-female jumper wires and push them onto ena, in1, in2, in3, in4, and enb of the 
l298n. Then connect ena to GP14, in1 to GP15, in2 to GP16, in3 to GP18, in4 to GP19, and enb to GP13. Then connect any GND pin on the pico to the negative rail of the full sized breadboard. (note: make sure you put the two negative rails on the full sized breadboard together with a wire.)
Then, take a wire from the 5V OUT of the L298N and wire it to the postive rail of the half breadboard. Then, take another wire and put one end in the postive rail and the other in the pico's 
VSYS pin so it can run off the battery pack. Then, push the S8050 transistor with the flat side facing you into three empty rows of the breadboard. Connect the left leg to the negative rail, 
connect a 1k resistor going to GP21 of the pico to the middle leg, and connect the leg opposite of the postive sign of the buzzer to the right leg. Then connect the postive side of the buzzer to 3v3 OUT of the pico. 
Now lets move on to the esp32. Make sure that the camera is attached to the esp32. Then wire pin 21 of the esp32 to GP0 of the pico, and wire pin 47 of the esp32 to GP1 of the pico. This will be
how the two microcontrollers will communicate. Then, connect GND on the esp32 to the negative rail of the breadboard. Thats actually all the wiring for the esp32! Now
we have to wire up the battery pack. Take the red power wire and put it to the 12V screw terminal on the L298N. Then take the black wire
and wire it to the negative rail of the breadboard to get a common ground. Then, take another jumper wire, attach one end to the 
negative rail and another wire to the GND screw terminal on the L298N. Then, take the motor wires and attach them to each side
of the L298N. Make sure to test the motors to make sure the placement of the wires are correct. Then, strap on the power bank on the chassis
to power the esp32. Then, turn on the battery pack and connect the esp32 to the power bank. The code for the web server is on the esp32, so all you have to do is type in the web address on the device you want to use. Then, you can control the robot directly from the device.
