from pathlib import Path
import torch
import gymnasium as gym
from safetensors.torch import load_file
import numpy as np
import json

import gym_pusht
import lerobot

from lerobot.policies.act.configuration_act import ACTConfig
from lerobot.policies.act.modeling_act import ACTPolicy
from lerobot.configs.types import FeatureType

# 1. 定義特徵適配器，解決 json 載入後 dict 沒有 .type 屬性的問題
class FeatureAdapter:
    def __init__(self, d):
        self.__dict__.update(d)
        if isinstance(self.type, str):
            for ft_enum in FeatureType:
                if ft_enum.value == self.type or ft_enum.name == self.type:
                    self.type = ft_enum
                    break

checkpoint_path = Path(r"/Users/samshum/Library/Mobile Documents/com~apple~CloudDocs/VTC/IT114124/Semester4/ITE4116M/LeRobotArm/outputs/train/my_pusht_experiment_augmented/checkpoints/last/pretrained_model")
device = torch.device("mps")

print(f"正在載入本地模型: {checkpoint_path}")

# 2. 手動讀取 config.json
config_file = checkpoint_path / "config.json"
with open(config_file, "r", encoding="utf-8") as f:
    config_dict = json.load(f)

# 移除 ACTConfig 不需要的 'type' 欄位
config_dict.pop("type", None)

# 將 input_features 和 output_features 內的 dict 轉為帶有屬性的對象
if "input_features" in config_dict and isinstance(config_dict["input_features"], dict):
    config_dict["input_features"] = {
        k: FeatureAdapter(v) if isinstance(v, dict) else v 
        for k, v in config_dict["input_features"].items()
    }

if "output_features" in config_dict and isinstance(config_dict["output_features"], dict):
    config_dict["output_features"] = {
        k: FeatureAdapter(v) if isinstance(v, dict) else v 
        for k, v in config_dict["output_features"].items()
    }

# 3. 初始化配置與模型
policy_cfg = ACTConfig(**config_dict)
policy = ACTPolicy(policy_cfg)

# 4. 載入權重
state_dict_path = checkpoint_path / "model.safetensors"
state_dict = load_file(state_dict_path, device=str(device))
policy.load_state_dict(state_dict)

policy.to(device)
policy.eval()
print("本地模型載入成功！")

# 5. 建立環境並開始測試
env = gym.make("gym_pusht/PushT", render_mode="human")

print("開始執行模擬測試...")
n_episodes = 10
total_rewards = []

for ep in range(n_episodes):
    observation, info = env.reset()
    done = False
    episode_reward = 0
    
    while not done:
        img = env.unwrapped.render()
        if img is None:
            img = np.zeros((96, 96, 3), dtype=np.uint8)
            
        img_tensor = torch.from_numpy(img).permute(2, 0, 1).float() / 255.0
        
        batch = {}
        batch["observation.image"] = img_tensor.unsqueeze(0).to(device)
        
        if isinstance(observation, torch.Tensor):
            obs_tensor = observation
        else:
            obs_tensor = torch.from_numpy(observation).float()
            
        if obs_tensor.shape[-1] == 5:
            obs_tensor = obs_tensor[..., :2]
            
        batch["observation.state"] = obs_tensor.unsqueeze(0).to(device)
        
        with torch.no_grad():
            action = policy.select_action(batch)
        
        action_np = action.squeeze(0).cpu().numpy()
        observation, reward, terminated, truncated, info = env.step(action_np)
        
        episode_reward += reward
        done = terminated or truncated
        
    total_rewards.append(episode_reward)
    print(f"第 {ep+1} 回合結束，累積獎勵: {episode_reward}")

env.close()
print(f"測試完成！平均獎勵: {sum(total_rewards) / n_episodes}")