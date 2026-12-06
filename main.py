# Screen Cat V6.1 - Android / Kivy / Pyjnius
# Keep the PNG and WAV files beside main.py.
# Set the size in PetApp.build and speeds in FloatWindow.__init__.

import math
import os
import random
import time
import traceback

from android.runnable import run_on_ui_thread
from jnius import autoclass, cast, PythonJavaClass, java_method

PythonActivity = autoclass('org.kivy.android.PythonActivity')
Context = autoclass('android.content.Context')
Settings = autoclass('android.provider.Settings')
LayoutParams = autoclass('android.view.WindowManager$LayoutParams')
FrameLayout = autoclass('android.widget.FrameLayout')
FrameParams = autoclass('android.widget.FrameLayout$LayoutParams')
ImageView = autoclass('android.widget.ImageView')
ScaleType = autoclass('android.widget.ImageView$ScaleType')
BitmapFactory = autoclass('android.graphics.BitmapFactory')
Handler = autoclass('android.os.Handler')
Looper = autoclass('android.os.Looper')
Point = autoclass('android.graphics.Point')
MediaPlayer = autoclass('android.media.MediaPlayer')

ASSET_DIR = os.path.dirname(os.path.abspath(__file__))


class PetTick(PythonJavaClass):
    __javainterfaces__ = ['java/lang/Runnable']
    __javacontext__ = 'app'

    def __init__(self, owner):
        super().__init__()
        self.owner = owner

    @java_method('()V')
    def run(self):
        self.owner.tick()


class PetTouch(PythonJavaClass):
    __javainterfaces__ = ['android/view/View$OnTouchListener']
    __javacontext__ = 'app'

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.last_tap = None
        self.moved = False

    @java_method('(Landroid/view/View;Landroid/view/MotionEvent;)Z')
    def onTouch(self, view, event):
        pet = self.owner
        action = event.getActionMasked()
        x = event.getRawX()
        y = event.getRawY()

        if action == 0:
            pet.dragging = True
            self.start_x = x
            self.start_y = y
            self.window_x = pet.x
            self.window_y = pet.y
            self.moved = False
            return True

        if action == 2:
            dx = x - self.start_x
            dy = y - self.start_y
            if abs(dx) + abs(dy) > 8 * pet.density:
                self.moved = True
                self.last_tap = None
            if self.moved:
                pet.x = self.window_x + dx
                pet.y = self.window_y + dy
                pet.update_position()
            return True

        if action in (1, 3):
            pet.dragging = False
            pet.mode = 'rest'
            pet.next_mode = time.monotonic() + 3
            if action == 1 and not self.moved:
                now = time.monotonic()
                if self.last_tap is not None and now - self.last_tap <= pet.double_tap_time:
                    self.last_tap = None
                    pet.close(True)
                else:
                    self.last_tap = now
            else:
                self.last_tap = None
            return True

        return True


class FloatWindow:
    def __init__(self, width=240, height=240, x=100, y=100):
        self.width = width
        self.height = height
        self.x = float(x)
        self.y = float(y)
        self.walk_speed = 45
        self.run_speed = 150
        self.sound_min = 10
        self.sound_max = 25
        self.double_tap_time = 0.4
        self.volume = 0.45
        self.walk_fps = 7
        self.run_fps = 12
        self.frames = {}
        self.frame_time = 0.0
        self.current_frame = None
        self.facing = 1
        self.asset_dir = None
        self.visible = False
        self.dragging = False
        self.players = {}
        self.mode = 'rest'
        self.vx = 0.0
        self.vy = 0.0
        self.root = None
        self.status = print
        self.on_visible = None
        self.waiting_permission = False
        self.stage = "Starting"

    def report(self, message):
        print(message)
        self.status(message)

    @run_on_ui_thread
    def show(self):
        if self.visible:
            self.report("Cat is already visible")
            return
        try:
            self.create_window()
        except Exception as exc:
            traceback.print_exc()
            if not self.visible and self.asset_dir is not None:
                self.asset_dir = None
                self.frames.clear()
            self.report(f"{self.stage}: {type(exc).__name__}: {exc}")

    def create_window(self):
        if self.visible:
            return

        self.stage = "Activity"
        self.activity = PythonActivity.mActivity
        self.stage = "Overlay permission"
        if not Settings.canDrawOverlays(self.activity):
            self.waiting_permission = True
            self.report("Allow display over other apps, then return to the app.")
            Intent = autoclass('android.content.Intent')
            Uri = autoclass('android.net.Uri')
            intent = Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                            Uri.parse('package:' + self.activity.getPackageName()))
            self.activity.startActivity(intent)
            return

        self.waiting_permission = False
        self.stage = "WindowManager"
        self.wm = cast("android.view.WindowManager",
                       self.activity.getSystemService("window"))
        self.density = self.activity.getResources().getDisplayMetrics().density
        self.dragging = False
        self.stage = "Layout"

        self.params = LayoutParams(self.width, self.height, 2038, 8, -3)
        self.params.gravity = 51
        self.root = FrameLayout(self.activity)
        self.root.setBackgroundColor(0)
        self.cat = ImageView(self.activity)
        self.cat.setScaleType(ScaleType.FIT_CENTER)
        self.stage = "Image assets"
        self.asset_dir = ASSET_DIR
        for name, count in (('rest', 1), ('walk', 4), ('run', 4)):
            images = []
            for i in range(count):
                filename = 'rest.png' if name == 'rest' else f'{name}{i}.png'
                bitmap = BitmapFactory.decodeFile(os.path.join(self.asset_dir, filename))
                if bitmap is None:
                    raise RuntimeError('Cannot decode ' + filename)
                images.append(bitmap)
            self.frames[name] = images
        self.current_frame = None
        self.draw_frame('rest', 0)
        self.root.addView(self.cat, FrameParams(-1, -1))

        self.stage = "Screen bounds"
        self.refresh_bounds()
        self.clamp_position()
        self.params.x = int(self.x)
        self.params.y = int(self.y)
        self.stage = "Add overlay"
        self.wm.addView(self.root, self.params)
        self.visible = True
        self.report("Cat is visible")

        warnings = []
        self.stage = "Touch listeners"
        try:
            self.touch = PetTouch(self)
            self.cat.setOnTouchListener(self.touch)
        except Exception as exc:
            warnings.append('Touch: ' + str(exc))
            traceback.print_exc()

        self.stage = "Animation handler"
        self.handler = Handler(Looper.getMainLooper())
        self.runner = PetTick(self)

        now = time.monotonic()
        self.last_tick = now
        self.next_bounds = now + 0.25
        self.next_mode = now + 2
        self.next_sound = now + random.uniform(4, 8)
        self.first_sound = True
        self.mode = 'rest'
        self.frame_time = 0.0
        self.handler.post(self.runner)
        self.stage = "Audio"
        for name in ("meow", "purr"):
            self.load_sound(name)
        message = "Cat is visible - sounds: " + str(len(self.players))
        if warnings:
            message += "\n" + "\n".join(warnings)
        self.report(message)
        if self.on_visible is not None:
            self.on_visible()

    def refresh_bounds(self):
        old_x = getattr(self, 'max_x', None)
        old_y = getattr(self, 'max_y', None)
        try:
            manager = self.activity.getApplicationContext().getSystemService('display')
            display = cast('android.hardware.display.DisplayManager', manager).getDisplay(0)
            if display is None:
                display = self.wm.getDefaultDisplay()
            real = Point()
            display.getRealSize(real)
            usable = Point()
            display.getSize(usable)
            width, height = real.x, real.y
            if (usable.x > 0 and usable.y > 0
                    and usable.x <= width and usable.y <= height
                    and (usable.x >= usable.y) == (width >= height)):
                width, height = usable.x, usable.y
        except Exception:
            point = Point()
            self.wm.getDefaultDisplay().getSize(point)
            width, height = point.x, point.y

        self.orientation = 'landscape' if width > height else 'portrait'
        self.max_x = max(0, width - self.width)
        self.max_y = max(0, height - self.height)

        if old_x is not None and old_y is not None:
            if (old_x, old_y) != (self.max_x, self.max_y):
                if not self.dragging:
                    self.x = self.x / old_x * self.max_x if old_x else self.max_x / 2
                    self.y = self.y / old_y * self.max_y if old_y else self.max_y / 2
                self.clamp_position()

    def clamp_position(self):
        self.x = max(0.0, min(self.x, self.max_x))
        self.y = max(0.0, min(self.y, self.max_y))

    def update_position(self):
        self.clamp_position()
        self.params.x = int(self.x)
        self.params.y = int(self.y)
        self.wm.updateViewLayout(self.root, self.params)

    def choose_mode(self, now):
        self.mode = random.choice(['rest', 'rest', 'walk', 'walk', 'run'])
        self.frame_time = 0.0
        if self.mode == 'rest':
            self.next_mode = now + random.uniform(3, 9)
            return

        speed = self.walk_speed if self.mode == 'walk' else self.run_speed
        angle = random.uniform(0, math.tau)
        self.vx = math.cos(angle) * speed * self.density
        self.vy = math.sin(angle) * speed * self.density
        self.next_mode = now + random.uniform(2, 5)

    def tick(self):
        if not self.visible:
            return
        now = time.monotonic()
        dt = min(now - self.last_tick, 0.1)
        self.last_tick = now
        try:
            if now >= self.next_bounds:
                old_bounds = (self.max_x, self.max_y)
                self.refresh_bounds()
                self.next_bounds = now + 0.25
                if old_bounds != (self.max_x, self.max_y):
                    self.update_position()

            if not self.dragging:
                if now >= self.next_mode:
                    self.choose_mode(now)

                if self.mode != 'rest':
                    self.x += self.vx * dt
                    self.y += self.vy * dt
                    if self.max_x > 0 and (self.x < 0 or self.x > self.max_x):
                        self.vx = -self.vx
                    if self.max_y > 0 and (self.y < 0 or self.y > self.max_y):
                        self.vy = -self.vy
                    self.update_position()

                    fps = self.run_fps if self.mode == 'run' else self.walk_fps
                    self.frame_time += dt
                    frame = int(self.frame_time * fps) % len(self.frames[self.mode])
                    if self.vx != 0:
                        self.facing = 1 if self.vx > 0 else -1
                    self.draw_frame(self.mode, frame)
                else:
                    self.frame_time = 0.0
                    self.draw_frame('rest', 0)
            else:
                self.draw_frame('rest', 0)

            if now >= self.next_sound:
                sound = 'meow' if self.first_sound else random.choice(['meow', 'meow', 'purr'])
                self.first_sound = False
                if sound == 'purr' and not self.dragging:
                    self.mode = 'rest'
                    self.next_mode = now + 5
                self.play(sound)
                self.next_sound = now + random.uniform(self.sound_min, self.sound_max)

        except Exception as exc:
            traceback.print_exc()
            self.report(f"Animation: {type(exc).__name__}: {exc}")
            return

        if self.visible:
            self.handler.postDelayed(self.runner, 40)

    def draw_frame(self, mode, index):
        direction = 1 if mode == 'rest' else self.facing
        key = (mode, index, direction)
        if key != self.current_frame:
            self.cat.setImageBitmap(self.frames[mode][index])
            self.cat.setScaleX(float(direction))
            self.current_frame = key

    def load_sound(self, name):
        for ext in ('.ogg', '.mp3', '.wav'):
            path = os.path.join(self.asset_dir, name + ext)
            if not os.path.isfile(path):
                continue
            player = None
            try:
                player = MediaPlayer()
                player.setDataSource(path)
                player.prepare()
                player.setVolume(float(self.volume), float(self.volume))
                self.players[name] = player
                return
            except Exception as exc:
                print('Sound error:', exc)
                if player is not None:
                    player.release()

    def play(self, name):
        player = self.players.get(name)
        if player is None:
            return
        try:
            for other in self.players.values():
                if other.isPlaying():
                    other.pause()
            player.seekTo(0)
            player.start()
        except Exception as exc:
            print('Playback error:', exc)

    @run_on_ui_thread
    def close(self, exit_app=False):
        if not self.visible:
            return
        self.visible = False
        try:
            if hasattr(self, "handler") and hasattr(self, "runner"):
                try:
                    self.handler.removeCallbacks(self.runner)
                except Exception as exc:
                    print('Handler close error:', exc)
            for player in self.players.values():
                try:
                    player.release()
                except Exception as exc:
                    print('Audio close error:', exc)
            self.players.clear()
            try:
                self.wm.removeView(self.root)
            except Exception as exc:
                print('Close error:', exc)
            self.root = None
            self.frames.clear()
            self.cat = None
            if self.asset_dir is not None:
                self.asset_dir = None
        finally:
            if exit_app:
                self.activity.finishAndRemoveTask()


from kivy.app import App
from kivy.clock import Clock
from kivy.uix.label import Label
from android.runnable import run_on_ui_thread


class PetApp(App):
    def build(self):
        self.pet = FloatWindow(240, 240, 100, 100)
        self.pet.status = self.show_status
        self.pet.on_visible = self.hide_main
        self.status = Label(text='Starting cat...')
        self.status.bind(size=lambda obj, size: setattr(obj, 'text_size', size))
        return self.status

    def show_status(self, message):
        Clock.schedule_once(lambda dt: setattr(self.status, 'text', str(message)), 0)

    def on_start(self):
        Clock.schedule_once(lambda dt: self.pet.show(), 0.1)

    @run_on_ui_thread
    def hide_main(self):
        try:
            moved = PythonActivity.mActivity.moveTaskToBack(True)
            if not moved:
                self.show_status('Cat is visible. Press Home to hide this screen.')
        except Exception as exc:
            self.show_status('Cat is visible. Press Home: ' + str(exc))

    def on_pause(self):
        return True

    def on_resume(self):
        if self.pet.waiting_permission:
            self.retry_permission()

    @run_on_ui_thread
    def retry_permission(self):
        if Settings.canDrawOverlays(PythonActivity.mActivity):
            self.pet.show()
        else:
            self.show_status('Overlay permission is required. Grant it and restart.')

    def on_stop(self):
        self.pet.close()


if __name__ == "__main__":
    PetApp().run()
