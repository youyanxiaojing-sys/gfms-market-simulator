"""AI 交易员环境：可复现、走真实账本、观察值有限。"""
from gfms.lab.trader_env import TraderEnv


def test_env_reset_and_step_shapes() -> None:
    env = TraderEnv(seed=11, crowd_size=120, max_steps=8)
    obs = env.reset()
    assert len(obs) == 9
    assert all(-1000 <= value <= 1000 for value in obs)
    done = False
    while not done:
        obs, reward, done, info = env.step("buy_1")
        assert len(obs) == 9
        assert isinstance(reward, float)
    assert info["shares"] > 0


def test_env_is_deterministic_for_same_actions() -> None:
    def run() -> int:
        env = TraderEnv(seed=21, crowd_size=120, max_steps=10)
        env.reset()
        for index in range(10):
            _, _, done, info = env.step(index % 5)
            if done:
                break
        return info["equity"]

    assert run() == run()


def test_env_keeps_ledger_balanced() -> None:
    env = TraderEnv(seed=31, crowd_size=150, max_steps=6)
    env.reset()
    for index in range(6):
        _, _, done, _ = env.step([1, 2, 0, 3, 4, 0][index])
        if done:
            break
    health = env._terminal.health()
    assert health["currency_total"] == 0
    assert health["securities_total"] == 0
