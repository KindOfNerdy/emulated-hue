# Hue Emulation for Home Assistant

[![GitHub stars](https://img.shields.io/github/stars/KindOfNerdy/emulated-hue?style=social)](https://github.com/KindOfNerdy/emulated-hue)

Convert your Home Assistant instance to a fully functional Philips HUE bridge!
Control all lights connected to your Home Assistant box with HUE compatible apps/devices like the official Hue app, Hue essentials and Philips Ambilight+Hue etc.

This is a fork of [hass-emulated-hue/core](https://github.com/hass-emulated-hue/core). All credit for the emulator goes to the original authors. The upstream project has had no release since 2023 and its current image no longer starts, so this fork keeps it running as a Home Assistant add-on. It is not meant to take over the upstream project.

## What this fork changes

- Runs on current dependencies (pydantic 2, zeroconf 0.154 and others); the upstream image crashes at startup with pydantic 2.
- Colour temperature works with current Home Assistant again (Home Assistant only reports and accepts kelvin now).
- Hue and saturation are no longer rounded down to whole degrees and percent.
- Brightness reported to Hue clients is capped at 254.
- The saved light state is used at startup until Home Assistant reports the current one.
- New lights get the lowest free light ID instead of `max + 1` (Philips TVs only list IDs up to 63); a notification with a cleanup link shows up if an ID is higher.
- Optional `include_labels` filter: only lights carrying a given Home Assistant label are exported.
- Optional `segment_strips`: an LED strip with addressable segments (e.g. Aqara T1 via Zigbee2MQTT) shows up as several zone lights and is colored as a gradient.
- Its own image (`ghcr.io/kindofnerdy/emulated-hue`, amd64 and aarch64), security-scanned and rebuilt automatically when the base image or Debian packages get updates.

## Features
- Your Areas in Home Assistant will be auto created as rooms in the HUE app.
- All your Home Assistant lights will be supported with full functionality.
- Allow you to create your own HUE groups and scenes.
- Secured connection and authentication flow (unlike default emulated hue component in hass).
- Fully emulates a "V2" HUE bridge.
- Loosely coupled with HomeAssistant over low-latency websockets.
- Experimental support for HUE Entertainment (see below).

## Use cases
- You or your family like to use the HUE app for control over ALL your lights, so even non-Zigbee/HUE lights...
- You've replaced the Official HUE bridge with ZHA/zigbee2mqtt and you miss some original HUE features.
- You'd like to sync your lights with your TV/game (e.g. HUE Sync, Ambilight+HUE).

## How to run/install/use this thing ?
1. Add this repository to the add-on store (URL: `https://github.com/KindOfNerdy/emulated-hue`):

   [![Open your Home Assistant instance and show the add add-on repository dialog with this repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FKindOfNerdy%2Femulated-hue)

2. Install the **Emulated HUE (Fork)** add-on:

   [![Open your Home Assistant instance and show the dashboard of an add-on.](https://my.home-assistant.io/badges/supervisor_addon.svg)](https://my.home-assistant.io/redirect/supervisor_addon/?addon=01b3ed0a_emulated_hue_fork&repository_url=https%3A%2F%2Fgithub.com%2FKindOfNerdy%2Femulated-hue)

3. Start the add-on and it will work instantly. Do not run it next to the official add-on (same ports).

Once started, it will be available as a HUE bridge on your network.

The repository also offers **Emulated HUE (Fork, Dev)**, a development build on
other ports (8080/8443) with its own data directory and without discovery. It is
only there to try new builds next to the production add-on; do not pair devices
with it. See [addon-dev/README.md](addon-dev/README.md).

## How to connect to the virtual bridge ?
- From your app/device (for example the official HUE app) search for HUE bridges.
- Once the bridge is found by your app/device, there's a notification sent to Home Assistant if you want to enable pairing mode (same as pressing the physical button on the real bridge). It will show you a message in the notification area WITHIN Home Assistant.
- Once you enabled pairing mode, your app has 30 seconds to connect.

## Important notes
- This virtual bridge runs at HTTP port 80 and HTTPS port 443 on your local network. These ports can not be changed as the HUE infrastructure requires them to be at these defaults.
- If you're running the previous/legacy emulated HUE component in HASS, make sure to disable it first.
- Remote Connection support is not available. This thing is local only (which is actually a good thing perhaps?).

## Notes on Philips HUE Entertainment API support
The [Hue Entertainment API](https://developers.meethue.com/develop/hue-entertainment/philips-hue-entertainment-api/) supports a communication protocol which allows a light streaming functionality with the Philips Hue System. Using this protocol, it is possible to stream lighting effects to multiple lights in parallel with a high update rate. It's used for new Ambilight+HUE TV's and the HUE Sync app on PC and Mac.

We've created a (highly experimental!) python implementation of this streaming protocol that actually works pretty well altough not as good as it's original. While packets are indeed live streamed (at a rate between 25-50 messages per second) to our virtual bridge, we unpack them and convert them to commands the light implementations can understand at a more sane rate level (throttling). We choose some settings which result in a nice effect with not too much delay without completely overloading a platform. This means that the Entertainment mode will work with **any light** connected to Home Assistant. Cool! 

The next step we have in mind is, if you own official HUE lights connected to ZHA, to forward the special Entertainment packets into the Zigbee mesh, resulting in the real streaming experience (realtime effects with no delay). 


## Backlog / TODO / Ideas:
- Support other device types, like switches ?
- Forward Entertainment UDP packages to Zigbee mesh for Official HUE lights that natively support the feature.
- Read HASS scenes to HUE ?
- Create HUE scenes, push to HASS scenes ?
- Support for routines / automations ?

Please use the [issue tracker of this fork](https://github.com/KindOfNerdy/emulated-hue/issues) for problems with the add-on.


## FAQ


#### I do not want to have all my Home Assistant lights imported to HUE
By default all your Home Assistant lights and areas will be imported to get you started quickly but you can customize this.
In your Home Assistant config directory you'll find a folder for emulated_hue witha file called emulated_hue.json.
In that file you can disable lights or groups by setting enabled to false.
You can also delete a light in the HUE app. That will also mark the light as disabled.



#### When I enable Entertainment mode my light/platform gets overwhelmed with commands

Entertainment mode is heavy. It will send multiple commands per second to each light. If you hardware can't cope up with this we have an advanced little setting hidden in the above mentioned emulated_hue.json config file called "entertainment_throttle". Set a value (in milliseconds) to throttle requests to this light. A good value to start with is 500. Remember to stop the addon before you start editing this file.



#### How does this thing differ from the existing solution diyHue ?

diyHue was created to be a hub on it's own. You can directly connect your lights and devices to it and it. You can see it as a minimal competitor for Home automation solutions like Home Assistant. Our approach is that we want to use Home Assistant as the "hub" connected to all our lights and devices. This emulator is just a translator between Home Assistant and the HUE api protocol and does not have any internal logic. 


#### How does this thing differ from the default emulated hue component in Home Assistant ?
The emulated Hue component in Home Assistant is a very basic implemention of the HUE API for the V1 HUE bridge which is soon to be discontinued by Philips. At that time it was meant to get Alexa/Google Home devices working with Home Assistant. In the meanwhile other solutions are available for that so the component is more or less obsolete.


#### Why is this an addon and not a Home Assistant integration
Well this project actually started as integration, but we ran into some serious trouble:
1) HUE requires the HUB to be on HTTP port 80 and HTTPS port 443
2) The entertainment mode executable is not working with the Alpine docker image from Home Assistant.

The current approach gives you the flexibility of running the emulated HUE bridge on a diferent machine than HA.

#### How can I detect when entertainment is started?
We now provide a binary sensor `binary_sensor.emulated_hue_entertainment_active` that will allow you to detect this event in Home Assistant.


## Support

If this keeps your Ambilight+Hue running, a ⭐ on GitHub helps others find the add-on. And if you like, you can [buy me a coffee on Ko-fi](https://ko-fi.com/kindofnerdy) ☕
