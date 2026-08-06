> Rule #8 — Target Profile Explicitness (mcu / linux / accelerated)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #8 — Target Profile Explicitness (mcu / linux / accelerated)

| Profile | Exceptions | Boards | Algorithms |
|---|---|---|---|
| mcu | forbidden | Pixhawk 6X، MicoAir | LQR، Three-loop، SMC، H∞، INDI subset |
| linux | allowed | RPi 5، Jetson Nano | mcu set + LMPC + UKF15 + factor_graph |
| accelerated | allowed | Jetson Orin، Snapdragon | كُلّ شَيء + NMPC live + ML/CV |

- `board.yaml::profile` إلزاميّ — لا «embedded» ضِمنيّ
- `algorithm.applicable_profiles: [...]` إلزاميّ
- UI يُظهِر disabled لَمّا profile mismatch، endpoint 422
