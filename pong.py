from __future__ import annotations

import math
import random
import time
import tkinter as tk
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

WIDTH = 1000
HEIGHT = 650
FPS_MS = 16
TAU = math.tau

COL = {
    "bg": "#071018",
    "court": "#0b1722",
    "line": "#28445c",
    "line_hi": "#456d8d",
    "text": "#e9f7ff",
    "muted": "#8ea9bd",
    "p1": "#75d7ff",
    "p2": "#ff8f9f",
    "gold": "#ffd36b",
    "good": "#7dff9a",
    "bad": "#ff5470",
    "panel": "#101d2a",
    "panel2": "#172a3a",
}

BALL_START_UNITS = 6.5       # measured as pixels per frame at 60 FPS
BALL_GAIN_UNITS = 0.25       # fixed decimal gain per paddle exchange
TECH_SAFE_MAX_UNITS = 18.5   # hidden safety cap so the ball does not tunnel through paddles
BALL_R = 10
PADDLE_THICK = 18
CLASSIC_PADDLE_LEN = 122
TABLE_PADDLE_LEN = 142
PADDLE_SPEED = 410.0
START_TARGET_SCORE = 7

DIFFICULTIES: Dict[str, Dict[str, float]] = {
    # prediction = how often the AI correctly reads bank/ricochet shots.
    # reaction = how long the AI waits before updating its read of the ball.
    # The AI can still correct itself once the ball has a clean no-bank path,
    # because even a sleepy rectangle should understand a straight line eventually.
    "Easy": {"prediction": 0.70, "speed": 0.92, "reaction": 1.50, "noise": 150},
    "Normal": {"prediction": 0.80, "speed": 1.00, "reaction": 1.25, "noise": 115},
    "Hard": {"prediction": 0.90, "speed": 1.08, "reaction": 1.00, "noise": 78},
    "Very Hard": {"prediction": 0.95, "speed": 1.16, "reaction": 0.75, "noise": 38},
    "SUPER HARD": {"prediction": 1.00, "speed": 1.25, "reaction": 0.50, "noise": 0},
}
DIFFICULTY_NAMES = list(DIFFICULTIES.keys())
TARGET_SCORES = [5, 7, 11]


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def sign(v: float) -> int:
    return 1 if v >= 0 else -1


def speed_to_px(units: float) -> float:
    return units * 60.0


@dataclass
class ButtonBox:
    name: str
    rect: Tuple[float, float, float, float]


@dataclass
class Particle:
    x: float
    y: float
    vx: float
    vy: float
    life: float
    max_life: float
    r: float
    color: str


class PongExchange:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Pong Exchange")
        self.root.configure(bg=COL["bg"])
        self.root.minsize(840, 560)

        self.canvas = tk.Canvas(root, width=WIDTH, height=HEIGHT, bg=COL["bg"], highlightthickness=0)
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self.canvas.focus_set()

        self.w = WIDTH
        self.h = HEIGHT
        self.keys: set[str] = set()
        self.buttons: List[ButtonBox] = []
        self.pause_buttons: List[ButtonBox] = []

        # Menu settings.
        self.mode = "Single Player"  # Single Player or PvP
        self.layout = "Classic"      # Classic or Table
        self.difficulty_index = 1
        self.target_score_index = 1

        # Game state.
        self.state = "menu"  # menu, countdown, play, pause, point, gameover
        self.last_time = time.perf_counter()
        self.t = 0.0
        self.countdown = 0.0
        self.point_timer = 0.0
        self.message = ""
        self.winner_text = ""

        self.p1_score = 0
        self.p2_score = 0
        self.rally = 0
        self.ball_units = BALL_START_UNITS
        self.ball_x = WIDTH / 2
        self.ball_y = HEIGHT / 2
        self.ball_vx = 0.0
        self.ball_vy = 0.0
        self.ball_color = "#eaf8ff"
        self.ball_flash = 0.0
        self.ball_trail: List[Tuple[float, float, str]] = []

        self.p1_pos = HEIGHT / 2
        self.p2_pos = HEIGHT / 2
        self.p1_vel = 0.0
        self.p2_vel = 0.0

        self.ai_target = HEIGHT / 2
        self.ai_timer = 0.0
        self.ai_last_correct = False

        self.particles: List[Particle] = []
        self.score_flash = 0.0

        self.bind_events()
        self.loop()

    # ---------- basic geometry ----------
    @property
    def target_score(self) -> int:
        return TARGET_SCORES[self.target_score_index]

    @property
    def difficulty_name(self) -> str:
        return DIFFICULTY_NAMES[self.difficulty_index]

    @property
    def is_classic(self) -> bool:
        return self.layout == "Classic"

    @property
    def is_single(self) -> bool:
        return self.mode == "Single Player"

    def arena_rect(self) -> Tuple[float, float, float, float]:
        return 44.0, 70.0, self.w - 44.0, self.h - 50.0

    def paddle_half(self) -> float:
        return (CLASSIC_PADDLE_LEN if self.is_classic else TABLE_PADDLE_LEN) / 2

    def ball_speed_px(self) -> float:
        return speed_to_px(self.ball_units)

    def get_paddle_rects(self) -> Tuple[Tuple[float, float, float, float], Tuple[float, float, float, float]]:
        l, t, r, b = self.arena_rect()
        half = self.paddle_half()
        if self.is_classic:
            x1 = l + 36
            x2 = r - 36
            p1 = (x1 - PADDLE_THICK / 2, self.p1_pos - half, x1 + PADDLE_THICK / 2, self.p1_pos + half)
            p2 = (x2 - PADDLE_THICK / 2, self.p2_pos - half, x2 + PADDLE_THICK / 2, self.p2_pos + half)
        else:
            y1 = b - 34
            y2 = t + 34
            p1 = (self.p1_pos - half, y1 - PADDLE_THICK / 2, self.p1_pos + half, y1 + PADDLE_THICK / 2)
            p2 = (self.p2_pos - half, y2 - PADDLE_THICK / 2, self.p2_pos + half, y2 + PADDLE_THICK / 2)
        return p1, p2

    def ball_overlaps_rect(self, rect: Tuple[float, float, float, float]) -> bool:
        x1, y1, x2, y2 = rect
        closest_x = clamp(self.ball_x, x1, x2)
        closest_y = clamp(self.ball_y, y1, y2)
        dx = self.ball_x - closest_x
        dy = self.ball_y - closest_y
        return dx * dx + dy * dy <= BALL_R * BALL_R

    # ---------- events ----------
    def bind_events(self) -> None:
        self.canvas.bind("<Configure>", self.on_resize)
        self.canvas.bind("<Button-1>", self.on_click)
        self.root.bind("<KeyPress>", self.on_key_down)
        self.root.bind("<KeyRelease>", self.on_key_up)
        self.root.bind("<FocusOut>", lambda _e: self.keys.clear())

    def on_resize(self, event) -> None:
        self.w = max(840, int(event.width))
        self.h = max(560, int(event.height))
        self.clamp_paddles()

    def on_click(self, event) -> None:
        self.canvas.focus_set()
        if self.state == "menu":
            for btn in self.buttons:
                x1, y1, x2, y2 = btn.rect
                if x1 <= event.x <= x2 and y1 <= event.y <= y2:
                    self.activate_menu_button(btn.name)
                    return
        elif self.state == "pause":
            for btn in self.pause_buttons:
                x1, y1, x2, y2 = btn.rect
                if x1 <= event.x <= x2 and y1 <= event.y <= y2:
                    if btn.name == "resume":
                        self.resume_with_countdown()
                    elif btn.name == "menu":
                        self.state = "menu"
                    return
        elif self.state == "gameover":
            self.state = "menu"

    def on_key_down(self, event) -> None:
        k = event.keysym.lower()
        self.keys.add(k)

        if self.state == "menu":
            if k in ("return", "space"):
                self.start_game()
            elif k == "1":
                self.mode = "Single Player"
            elif k == "2":
                self.mode = "PvP"
            elif k == "d":
                self.cycle_difficulty()
            elif k == "l":
                self.cycle_layout()
            elif k == "t":
                self.cycle_target_score()
            return

        if self.state == "play":
            if k in ("p", "escape"):
                self.state = "pause"
                return

        if self.state == "pause":
            if k in ("p", "escape", "return", "space"):
                self.resume_with_countdown()
            elif k == "m":
                self.state = "menu"
            return

        if self.state == "gameover":
            if k == "r":
                self.start_game()
            elif k in ("m", "return", "space"):
                self.state = "menu"
            return

    def on_key_up(self, event) -> None:
        self.keys.discard(event.keysym.lower())

    def activate_menu_button(self, name: str) -> None:
        if name == "start":
            self.start_game()
        elif name == "mode":
            self.mode = "PvP" if self.mode == "Single Player" else "Single Player"
        elif name == "difficulty":
            self.cycle_difficulty()
        elif name == "layout":
            self.cycle_layout()
        elif name == "target":
            self.cycle_target_score()

    def cycle_difficulty(self) -> None:
        self.difficulty_index = (self.difficulty_index + 1) % len(DIFFICULTY_NAMES)

    def cycle_layout(self) -> None:
        self.layout = "Table" if self.layout == "Classic" else "Classic"

    def cycle_target_score(self) -> None:
        self.target_score_index = (self.target_score_index + 1) % len(TARGET_SCORES)

    # ---------- game setup ----------
    def start_game(self) -> None:
        self.p1_score = 0
        self.p2_score = 0
        self.rally = 0
        self.ball_units = BALL_START_UNITS
        self.particles.clear()
        self.ball_trail.clear()
        self.winner_text = ""
        self.reset_paddles()
        self.reset_ball(serve_dir=random.choice([-1, 1]))
        self.countdown = 3.2
        self.message = "READY"
        self.state = "countdown"

    def reset_paddles(self) -> None:
        l, t, r, b = self.arena_rect()
        if self.is_classic:
            self.p1_pos = (t + b) / 2
            self.p2_pos = (t + b) / 2
            self.ai_target = self.p2_pos
        else:
            self.p1_pos = (l + r) / 2
            self.p2_pos = (l + r) / 2
            self.ai_target = self.p2_pos
        self.p1_vel = 0.0
        self.p2_vel = 0.0

    def reset_ball(self, serve_dir: int) -> None:
        l, t, r, b = self.arena_rect()
        self.ball_x = (l + r) / 2
        self.ball_y = (t + b) / 2
        self.rally = 0
        self.ball_units = BALL_START_UNITS
        self.ball_color = self.color_for_rally()
        self.ball_flash = 0.0
        self.ball_trail.clear()
        angle_jitter = random.uniform(-0.28, 0.28)
        speed = self.ball_speed_px()
        if self.is_classic:
            base_angle = 0 if serve_dir > 0 else math.pi
            self.ball_vx = math.cos(base_angle + angle_jitter) * speed
            self.ball_vy = math.sin(base_angle + angle_jitter) * speed
        else:
            # In table layout, P1 is bottom and P2/AI is top.
            base_angle = -math.pi / 2 if serve_dir < 0 else math.pi / 2
            self.ball_vx = math.cos(base_angle + angle_jitter) * speed
            self.ball_vy = math.sin(base_angle + angle_jitter) * speed

    def resume_with_countdown(self) -> None:
        self.countdown = 3.2
        self.message = "RESUME"
        self.state = "countdown"

    # ---------- loop/update ----------
    def loop(self) -> None:
        now = time.perf_counter()
        dt = min(0.034, now - self.last_time)
        self.last_time = now
        self.t += dt

        if self.state == "play":
            self.update_game(dt)
        elif self.state == "countdown":
            self.update_countdown(dt)
        elif self.state == "point":
            self.update_point(dt)
        else:
            self.update_effects(dt)

        self.draw()
        self.root.after(FPS_MS, self.loop)

    def update_countdown(self, dt: float) -> None:
        self.update_effects(dt)
        self.countdown -= dt
        if self.countdown <= 0:
            self.state = "play"

    def update_point(self, dt: float) -> None:
        self.update_effects(dt)
        self.point_timer -= dt
        if self.point_timer <= 0:
            if self.p1_score >= self.target_score:
                self.winner_text = "PLAYER 1 WINS"
                self.state = "gameover"
            elif self.p2_score >= self.target_score:
                self.winner_text = "AI WINS" if self.is_single else "PLAYER 2 WINS"
                self.state = "gameover"
            else:
                # Serve toward the player who lost the previous point, keeping rallies fair.
                serve_dir = 1 if self.message.startswith("P1") else -1
                self.reset_ball(serve_dir=serve_dir)
                self.countdown = 1.5
                self.state = "countdown"

    def update_game(self, dt: float) -> None:
        self.update_effects(dt)
        self.move_paddles(dt)
        if self.is_single:
            self.update_ai(dt)
        self.update_ball(dt)

    def update_effects(self, dt: float) -> None:
        self.score_flash = max(0.0, self.score_flash - dt * 2.8)
        self.ball_flash = max(0.0, self.ball_flash - dt * 3.8)
        for p in list(self.particles):
            p.life -= dt
            p.x += p.vx * dt
            p.y += p.vy * dt
            p.vx *= 0.985
            p.vy *= 0.985
            if p.life <= 0:
                self.particles.remove(p)

    # ---------- paddle/AI ----------
    def move_paddles(self, dt: float) -> None:
        old_p1 = self.p1_pos
        old_p2 = self.p2_pos
        if self.is_classic:
            d1 = (1 if "s" in self.keys else 0) - (1 if "w" in self.keys else 0)
            if self.is_single:
                d2 = 0
            else:
                d2 = (1 if "down" in self.keys else 0) - (1 if "up" in self.keys else 0)
        else:
            d1 = (1 if "d" in self.keys else 0) - (1 if "a" in self.keys else 0)
            if self.is_single:
                d2 = 0
            else:
                d2 = (1 if "right" in self.keys else 0) - (1 if "left" in self.keys else 0)

        self.p1_pos += d1 * PADDLE_SPEED * dt
        if not self.is_single:
            self.p2_pos += d2 * PADDLE_SPEED * dt
        self.clamp_paddles()
        self.p1_vel = (self.p1_pos - old_p1) / max(dt, 0.0001)
        if not self.is_single:
            self.p2_vel = (self.p2_pos - old_p2) / max(dt, 0.0001)

    def clamp_paddles(self) -> None:
        l, t, r, b = self.arena_rect()
        half = self.paddle_half()
        if self.is_classic:
            self.p1_pos = clamp(self.p1_pos, t + half, b - half)
            self.p2_pos = clamp(self.p2_pos, t + half, b - half)
        else:
            self.p1_pos = clamp(self.p1_pos, l + half, r - half)
            self.p2_pos = clamp(self.p2_pos, l + half, r - half)

    def update_ai(self, dt: float) -> None:
        old = self.p2_pos
        difficulty = DIFFICULTIES[self.difficulty_name]
        self.ai_timer -= dt
        if self.ai_timer <= 0:
            # Reaction time is a real delay now. The AI keeps chasing its old read
            # until this timer expires, instead of recalculating every frame like a
            # caffeinated wall with a scholarship in geometry.
            self.ai_timer += difficulty["reaction"]
            if self.ai_timer <= 0:
                self.ai_timer = difficulty["reaction"]
            self.ai_target = self.choose_ai_target()

        speed = PADDLE_SPEED * difficulty["speed"]
        delta = self.ai_target - self.p2_pos
        step = clamp(delta, -speed * dt, speed * dt)
        self.p2_pos += step
        self.clamp_paddles()
        self.p2_vel = (self.p2_pos - old) / max(dt, 0.0001)

    def choose_ai_target(self) -> float:
        difficulty = DIFFICULTIES[self.difficulty_name]
        correct = random.random() <= difficulty["prediction"]
        self.ai_last_correct = correct
        l, t, r, b = self.arena_rect()

        if self.is_classic:
            # AI is the right paddle. If the ball is leaving it, recover toward center.
            if self.ball_vx <= 0:
                center = (t + b) / 2
                return center + math.sin(self.t * 1.3) * 18
            target, direct_target, will_ricochet = self.predict_y_at_x_info(r - 36)
            if not correct:
                # Prediction accuracy only matters while a wall bounce is still coming.
                # Once the ball has a clean no-bank path, the AI is allowed to fix its read.
                if will_ricochet:
                    target = self.ball_y + random.uniform(-difficulty["noise"], difficulty["noise"])
                else:
                    target = direct_target
            return clamp(target, t + self.paddle_half(), b - self.paddle_half())

        # Table mode: AI is the top paddle.
        if self.ball_vy >= 0:
            center = (l + r) / 2
            return center + math.sin(self.t * 1.2) * 22
        target, direct_target, will_ricochet = self.predict_x_at_y_info(t + 34)
        if not correct:
            if will_ricochet:
                target = self.ball_x + random.uniform(-difficulty["noise"], difficulty["noise"])
            else:
                target = direct_target
        return clamp(target, l + self.paddle_half(), r - self.paddle_half())

    def predict_y_at_x(self, target_x: float) -> float:
        target, _direct_target, _will_ricochet = self.predict_y_at_x_info(target_x)
        return target

    def predict_y_at_x_info(self, target_x: float) -> Tuple[float, float, bool]:
        _l, t, _r, b = self.arena_rect()
        if abs(self.ball_vx) < 0.001:
            return self.ball_y, self.ball_y, False
        time_to = (target_x - self.ball_x) / self.ball_vx
        if time_to < 0:
            return self.ball_y, self.ball_y, False
        direct_y = self.ball_y + self.ball_vy * time_to
        min_y = t + BALL_R
        max_y = b - BALL_R
        will_ricochet = direct_y < min_y or direct_y > max_y
        return self.reflect_between(direct_y, min_y, max_y), direct_y, will_ricochet

    def predict_x_at_y(self, target_y: float) -> float:
        target, _direct_target, _will_ricochet = self.predict_x_at_y_info(target_y)
        return target

    def predict_x_at_y_info(self, target_y: float) -> Tuple[float, float, bool]:
        l, _t, r, _b = self.arena_rect()
        if abs(self.ball_vy) < 0.001:
            return self.ball_x, self.ball_x, False
        time_to = (target_y - self.ball_y) / self.ball_vy
        if time_to < 0:
            return self.ball_x, self.ball_x, False
        direct_x = self.ball_x + self.ball_vx * time_to
        min_x = l + BALL_R
        max_x = r - BALL_R
        will_ricochet = direct_x < min_x or direct_x > max_x
        return self.reflect_between(direct_x, min_x, max_x), direct_x, will_ricochet

    @staticmethod
    def reflect_between(value: float, lo: float, hi: float) -> float:
        span = hi - lo
        if span <= 0:
            return lo
        value = (value - lo) % (span * 2)
        if value > span:
            value = span * 2 - value
        return lo + value

    # ---------- ball ----------
    def update_ball(self, dt: float) -> None:
        speed = max(1.0, math.hypot(self.ball_vx, self.ball_vy))
        substeps = int(clamp(math.ceil(speed * dt / 7.5), 1, 24))
        step_dt = dt / substeps
        for _ in range(substeps):
            self.ball_x += self.ball_vx * step_dt
            self.ball_y += self.ball_vy * step_dt
            if self.handle_wall_bounce():
                continue
            if self.handle_paddle_collision():
                continue
            if self.handle_score():
                return

        self.ball_trail.append((self.ball_x, self.ball_y, self.ball_color))
        if len(self.ball_trail) > 14:
            self.ball_trail.pop(0)

    def handle_wall_bounce(self) -> bool:
        l, t, r, b = self.arena_rect()
        bounced = False
        if self.is_classic:
            if self.ball_y - BALL_R < t:
                self.ball_y = t + BALL_R
                self.ball_vy = abs(self.ball_vy)
                bounced = True
            elif self.ball_y + BALL_R > b:
                self.ball_y = b - BALL_R
                self.ball_vy = -abs(self.ball_vy)
                bounced = True
        else:
            if self.ball_x - BALL_R < l:
                self.ball_x = l + BALL_R
                self.ball_vx = abs(self.ball_vx)
                bounced = True
            elif self.ball_x + BALL_R > r:
                self.ball_x = r - BALL_R
                self.ball_vx = -abs(self.ball_vx)
                bounced = True
        if bounced:
            self.spawn_sparks(self.ball_x, self.ball_y, "#6ea8ff", 5)
        return bounced

    def handle_paddle_collision(self) -> bool:
        p1, p2 = self.get_paddle_rects()
        if self.ball_overlaps_rect(p1) and self.ball_is_moving_toward_p1():
            self.bounce_from_paddle(player=1, rect=p1)
            return True
        if self.ball_overlaps_rect(p2) and self.ball_is_moving_toward_p2():
            self.bounce_from_paddle(player=2, rect=p2)
            return True
        return False

    def ball_is_moving_toward_p1(self) -> bool:
        return self.ball_vx < 0 if self.is_classic else self.ball_vy > 0

    def ball_is_moving_toward_p2(self) -> bool:
        return self.ball_vx > 0 if self.is_classic else self.ball_vy < 0

    def bounce_from_paddle(self, player: int, rect: Tuple[float, float, float, float]) -> None:
        x1, y1, x2, y2 = rect
        half = self.paddle_half()
        max_angle = math.radians(62)
        speed = self.exchange_ball((x1 + x2) / 2, (y1 + y2) / 2)
        paddle_vel = self.p1_vel if player == 1 else self.p2_vel
        spin_push = clamp(paddle_vel / PADDLE_SPEED, -1.0, 1.0) * 0.22

        if self.is_classic:
            center = (y1 + y2) / 2
            rel = clamp((self.ball_y - center) / half + spin_push, -1.0, 1.0)
            angle = rel * max_angle
            if player == 1:
                self.ball_x = x2 + BALL_R + 0.5
                self.ball_vx = math.cos(angle) * speed
                self.ball_vy = math.sin(angle) * speed
            else:
                self.ball_x = x1 - BALL_R - 0.5
                self.ball_vx = -math.cos(angle) * speed
                self.ball_vy = math.sin(angle) * speed
        else:
            center = (x1 + x2) / 2
            rel = clamp((self.ball_x - center) / half + spin_push, -1.0, 1.0)
            angle = rel * max_angle
            if player == 1:  # bottom paddle sends up
                self.ball_y = y1 - BALL_R - 0.5
                self.ball_vx = math.sin(angle) * speed
                self.ball_vy = -math.cos(angle) * speed
            else:  # top paddle sends down
                self.ball_y = y2 + BALL_R + 0.5
                self.ball_vx = math.sin(angle) * speed
                self.ball_vy = math.cos(angle) * speed

    def exchange_ball(self, x: float, y: float) -> float:
        self.rally += 1
        self.ball_units = min(TECH_SAFE_MAX_UNITS, self.ball_units + BALL_GAIN_UNITS)
        self.ball_color = self.color_for_rally()
        self.ball_flash = 0.35
        self.spawn_sparks(x, y, self.ball_color, 11)
        return self.ball_speed_px()

    def color_for_rally(self) -> str:
        if self.rally < 4:
            return "#eaf8ff"
        if self.rally < 8:
            return "#fff27a"
        if self.rally < 12:
            return "#ffb65c"
        if self.rally < 17:
            return "#ff5a67"
        return "#b678ff"

    def handle_score(self) -> bool:
        l, t, r, b = self.arena_rect()
        if self.is_classic:
            if self.ball_x + BALL_R < l:
                self.score_point(player=2)
                return True
            if self.ball_x - BALL_R > r:
                self.score_point(player=1)
                return True
        else:
            if self.ball_y - BALL_R > b:
                self.score_point(player=2)
                return True
            if self.ball_y + BALL_R < t:
                self.score_point(player=1)
                return True
        return False

    def score_point(self, player: int) -> None:
        if player == 1:
            self.p1_score += 1
            self.message = "P1 SCORES"
        else:
            self.p2_score += 1
            self.message = "AI SCORES" if self.is_single else "P2 SCORES"
        self.score_flash = 1.0
        self.spawn_sparks(self.ball_x, self.ball_y, COL["gold"], 24)
        self.rally = 0
        self.ball_units = BALL_START_UNITS
        self.ball_trail.clear()
        self.point_timer = 1.0
        self.state = "point"

    # ---------- particles ----------
    def spawn_sparks(self, x: float, y: float, color: str, count: int) -> None:
        for _ in range(count):
            a = random.random() * TAU
            sp = random.uniform(40, 210)
            self.particles.append(
                Particle(
                    x=x,
                    y=y,
                    vx=math.cos(a) * sp,
                    vy=math.sin(a) * sp,
                    life=random.uniform(0.18, 0.42),
                    max_life=0.42,
                    r=random.uniform(1.5, 3.8),
                    color=color,
                )
            )
        if len(self.particles) > 180:
            self.particles = self.particles[-180:]

    # ---------- drawing ----------
    def draw(self) -> None:
        c = self.canvas
        c.delete("all")
        if self.state == "menu":
            self.draw_menu()
            return
        self.draw_game()
        if self.state == "pause":
            self.draw_pause()
        elif self.state == "countdown":
            self.draw_countdown()
        elif self.state == "point":
            self.draw_point_message()
        elif self.state == "gameover":
            self.draw_gameover()

    def draw_game(self) -> None:
        c = self.canvas
        l, t, r, b = self.arena_rect()
        c.create_rectangle(0, 0, self.w, self.h, fill=COL["bg"], outline="")
        c.create_rectangle(l, t, r, b, fill=COL["court"], outline=COL["line"], width=3)

        # Subtle background grid/centerline.
        if self.is_classic:
            mid = (l + r) / 2
            for y in range(int(t + 8), int(b), 34):
                c.create_line(mid, y, mid, y + 18, fill=COL["line_hi"], width=2)
            c.create_text(l + 12, t - 28, anchor="w", text=self.classic_controls_text(), fill=COL["muted"], font=("Consolas", 10, "bold"))
        else:
            mid = (t + b) / 2
            for x in range(int(l + 8), int(r), 34):
                c.create_line(x, mid, x + 18, mid, fill=COL["line_hi"], width=2)
            c.create_text(l + 12, t - 28, anchor="w", text=self.table_controls_text(), fill=COL["muted"], font=("Consolas", 10, "bold"))

        # Score and match info. No raw ball speed shown, by royal decree of better taste.
        p2_label = "AI" if self.is_single else "P2"
        c.create_text(self.w / 2, 26, text=f"P1 {self.p1_score}    {p2_label} {self.p2_score}", fill=COL["text"], font=("Consolas", 24, "bold"))
        info = f"{self.mode}  |  {self.layout}  |  First to {self.target_score}"
        if self.is_single:
            info += f"  |  {self.difficulty_name}"
        c.create_text(self.w / 2, 54, text=info, fill=COL["muted"], font=("Consolas", 10, "bold"))
        c.create_text(r - 12, t - 28, anchor="e", text=f"RALLY {self.rally}", fill=COL["gold"], font=("Consolas", 12, "bold"))

        self.draw_paddles()
        self.draw_ball()
        self.draw_particles()

        if self.score_flash > 0:
            c.create_rectangle(0, 0, self.w, self.h, fill="#ffffff", stipple="gray75", outline="")

    def draw_paddles(self) -> None:
        c = self.canvas
        p1, p2 = self.get_paddle_rects()
        self.round_rect(p1, COL["p1"], "#d3f6ff")
        self.round_rect(p2, COL["p2"], "#ffe2e7")

    def round_rect(self, rect: Tuple[float, float, float, float], fill: str, outline: str) -> None:
        # Tkinter has no native rounded rectangle on old installs, because convenience is illegal.
        x1, y1, x2, y2 = rect
        self.canvas.create_rectangle(x1, y1, x2, y2, fill=fill, outline=outline, width=2)

    def draw_ball(self) -> None:
        c = self.canvas
        for i, (x, y, col) in enumerate(self.ball_trail):
            alpha_r = BALL_R * (i + 1) / max(1, len(self.ball_trail))
            c.create_oval(x - alpha_r, y - alpha_r, x + alpha_r, y + alpha_r, fill=col, outline="")
        glow = 8 + self.ball_flash * 16
        c.create_oval(self.ball_x - BALL_R - glow, self.ball_y - BALL_R - glow, self.ball_x + BALL_R + glow, self.ball_y + BALL_R + glow, outline=self.ball_color, width=2)
        c.create_oval(self.ball_x - BALL_R, self.ball_y - BALL_R, self.ball_x + BALL_R, self.ball_y + BALL_R, fill=self.ball_color, outline="#ffffff", width=2)

    def draw_particles(self) -> None:
        c = self.canvas
        for p in self.particles:
            k = clamp(p.life / max(0.001, p.max_life), 0.0, 1.0)
            rr = p.r * (0.6 + k)
            c.create_oval(p.x - rr, p.y - rr, p.x + rr, p.y + rr, fill=p.color, outline="")

    def classic_controls_text(self) -> str:
        if self.is_single:
            return "P1: W/S   Pause: P or Esc"
        return "P1: W/S   P2: Up/Down   Pause: P or Esc"

    def table_controls_text(self) -> str:
        if self.is_single:
            return "P1: A/D   Pause: P or Esc"
        return "P1: A/D   P2: Left/Right   Pause: P or Esc"

    def draw_menu(self) -> None:
        c = self.canvas
        c.create_rectangle(0, 0, self.w, self.h, fill=COL["bg"], outline="")
        c.create_text(self.w / 2, 92, text="PONG EXCHANGE", fill=COL["text"], font=("Consolas", 38, "bold"))
        c.create_text(
            self.w / 2,
            132,
            text="Ping Pong Project",
            fill=COL["muted"],
            font=("Consolas", 12, "bold"),
        )

        self.buttons = []
        y = 190
        self.menu_button("start", self.w / 2 - 180, y, self.w / 2 + 180, y + 48, "START GAME", COL["gold"])
        y += 68
        self.menu_button("mode", self.w / 2 - 230, y, self.w / 2 + 230, y + 44, f"MODE: {self.mode}   [1/2]", COL["text"])
        y += 58
        if self.is_single:
            diff_text = f"DIFFICULTY: {self.difficulty_name}   [D]"
        else:
            diff_text = "DIFFICULTY: PvP ignores AI   [D]"
        self.menu_button("difficulty", self.w / 2 - 230, y, self.w / 2 + 230, y + 44, diff_text, COL["text"])
        y += 58
        self.menu_button("layout", self.w / 2 - 230, y, self.w / 2 + 230, y + 44, f"LAYOUT: {self.layout}   [L]", COL["text"])
        y += 58
        self.menu_button("target", self.w / 2 - 230, y, self.w / 2 + 230, y + 44, f"FIRST TO: {self.target_score}   [T]", COL["text"])

        c.create_text(
            self.w / 2,
            self.h - 82,
            text="Classic: P1 W/S, P2 Up/Down     Table: P1 A/D, P2 Left/Right",
            fill=COL["muted"],
            font=("Consolas", 11, "bold"),
        )
        c.create_text(self.w / 2, self.h - 52, text="By Rei", fill=COL["muted"], font=("Consolas", 10))

    def menu_button(self, name: str, x1: float, y1: float, x2: float, y2: float, text: str, color: str) -> None:
        self.buttons.append(ButtonBox(name, (x1, y1, x2, y2)))
        self.canvas.create_rectangle(x1, y1, x2, y2, fill=COL["panel"], outline=COL["line_hi"], width=2)
        self.canvas.create_text((x1 + x2) / 2, (y1 + y2) / 2, text=text, fill=color, font=("Consolas", 14, "bold"))

    def draw_pause(self) -> None:
        c = self.canvas
        c.create_rectangle(0, 0, self.w, self.h, fill="#000000", stipple="gray50", outline="")
        c.create_rectangle(self.w / 2 - 230, self.h / 2 - 135, self.w / 2 + 230, self.h / 2 + 135, fill=COL["panel"], outline=COL["line_hi"], width=3)
        c.create_text(self.w / 2, self.h / 2 - 84, text="PAUSED", fill=COL["text"], font=("Consolas", 28, "bold"))
        c.create_text(self.w / 2, self.h / 2 - 48, text="Ping Pong", fill=COL["muted"], font=("Consolas", 11, "bold"))
        self.pause_buttons = []
        self.pause_button("resume", self.w / 2 - 140, self.h / 2 - 12, self.w / 2 + 140, self.h / 2 + 34, "RESUME")
        self.pause_button("menu", self.w / 2 - 140, self.h / 2 + 52, self.w / 2 + 140, self.h / 2 + 98, "MAIN MENU")
        c.create_text(self.w / 2, self.h / 2 + 124, text=":)", fill=COL["muted"], font=("Consolas", 9))

    def pause_button(self, name: str, x1: float, y1: float, x2: float, y2: float, text: str) -> None:
        self.pause_buttons.append(ButtonBox(name, (x1, y1, x2, y2)))
        self.canvas.create_rectangle(x1, y1, x2, y2, fill=COL["panel2"], outline=COL["line_hi"], width=2)
        self.canvas.create_text((x1 + x2) / 2, (y1 + y2) / 2, text=text, fill=COL["text"], font=("Consolas", 14, "bold"))

    def draw_countdown(self) -> None:
        c = self.canvas
        c.create_rectangle(0, 0, self.w, self.h, fill="#000000", stipple="gray75", outline="")
        n = max(1, int(math.ceil(self.countdown)))
        c.create_text(self.w / 2, self.h / 2 - 28, text=str(n), fill=COL["gold"], font=("Consolas", 82, "bold"))
        c.create_text(self.w / 2, self.h / 2 + 48, text=self.message, fill=COL["text"], font=("Consolas", 16, "bold"))

    def draw_point_message(self) -> None:
        c = self.canvas
        c.create_rectangle(0, 0, self.w, self.h, fill="#000000", stipple="gray75", outline="")
        c.create_text(self.w / 2, self.h / 2 - 12, text=self.message, fill=COL["gold"], font=("Consolas", 34, "bold"))
        c.create_text(self.w / 2, self.h / 2 + 34, text="Rally reset.", fill=COL["muted"], font=("Consolas", 12, "bold"))

    def draw_gameover(self) -> None:
        c = self.canvas
        c.create_rectangle(0, 0, self.w, self.h, fill="#000000", stipple="gray50", outline="")
        c.create_rectangle(self.w / 2 - 250, self.h / 2 - 115, self.w / 2 + 250, self.h / 2 + 115, fill=COL["panel"], outline=COL["line_hi"], width=3)
        c.create_text(self.w / 2, self.h / 2 - 48, text=self.winner_text, fill=COL["gold"], font=("Consolas", 30, "bold"))
        c.create_text(self.w / 2, self.h / 2 - 8, text=f"Final Score: P1 {self.p1_score} - {self.p2_score} {'AI' if self.is_single else 'P2'}", fill=COL["text"], font=("Consolas", 14, "bold"))
        c.create_text(self.w / 2, self.h / 2 + 42, text="R = Rematch     M / Enter / Click = Main Menu", fill=COL["muted"], font=("Consolas", 11, "bold"))


def main() -> int:
    root = tk.Tk()
    PongExchange(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
