# Repository Coverage

[Full report](https://htmlpreview.github.io/?https://github.com/zomk3/roommindm/blob/python-coverage-comment-action-data/htmlcov/index.html)

| Name                                                               |    Stmts |     Miss |   Cover |   Missing |
|------------------------------------------------------------------- | -------: | -------: | ------: | --------: |
| custom\_components/roommind/\_\_init\_\_.py                        |      178 |       32 |     82% |135-136, 139-146, 151-168, 199-200, 203-213, 259, 277-278, 297-298 |
| custom\_components/roommind/binary\_sensor.py                      |       60 |        0 |    100% |           |
| custom\_components/roommind/climate.py                             |      481 |        1 |     99% |       754 |
| custom\_components/roommind/config\_flow.py                        |        9 |        0 |    100% |           |
| custom\_components/roommind/const.py                               |      292 |        0 |    100% |           |
| custom\_components/roommind/control/\_\_init\_\_.py                |        0 |        0 |    100% |           |
| custom\_components/roommind/control/analytics\_simulator.py        |      252 |        2 |     99% |   92, 125 |
| custom\_components/roommind/control/direct\_valve.py               |      142 |        0 |    100% |           |
| custom\_components/roommind/control/mpc\_controller.py             |     1717 |       54 |     97% |321, 367-368, 452-453, 459-460, 472-482, 926-928, 1022-1029, 1066-1068, 1110-1111, 1134, 1361, 2284, 2524, 2527, 2640-2642, 2667-2669, 2671-2681, 2710, 2824, 2915-2917, 3012-3014, 3039-3041, 3334, 3703, 3705, 3716, 3718, 3723, 3728, 3750, 3752 |
| custom\_components/roommind/control/mpc\_optimizer.py              |      512 |        2 |     99% |  773, 884 |
| custom\_components/roommind/control/residual\_heat.py              |       48 |        0 |    100% |           |
| custom\_components/roommind/control/solar.py                       |       83 |        1 |     99% |        75 |
| custom\_components/roommind/control/thermal\_model.py              |      625 |        3 |     99% |502, 581, 1460 |
| custom\_components/roommind/coordination/\_\_init\_\_.py           |        0 |        0 |    100% |           |
| custom\_components/roommind/coordination/humidity.py               |      142 |        0 |    100% |           |
| custom\_components/roommind/coordination/learning.py               |      277 |        3 |     99% |391-392, 443 |
| custom\_components/roommind/coordination/lifecycle.py              |      284 |        0 |    100% |           |
| custom\_components/roommind/coordination/master\_devices.py        |      435 |       22 |     95% |70-71, 110, 118, 124, 309, 314-319, 323, 351, 581, 617-618, 712-713, 732, 783-784, 803-808, 825-826 |
| custom\_components/roommind/coordination/overrides.py              |       58 |        0 |    100% |           |
| custom\_components/roommind/coordination/prices.py                 |       39 |        1 |     97% |        56 |
| custom\_components/roommind/coordination/room\_state.py            |       65 |        0 |    100% |           |
| custom\_components/roommind/coordination/sensors.py                |       96 |        0 |    100% |           |
| custom\_components/roommind/coordination/setpoints.py              |      154 |        2 |     99% |  193, 261 |
| custom\_components/roommind/coordination/shared.py                 |       15 |        0 |    100% |           |
| custom\_components/roommind/coordination/targets.py                |      115 |        0 |    100% |           |
| custom\_components/roommind/coordinator.py                         |      870 |       25 |     97% |438-439, 448, 456-461, 470-472, 530, 630-631, 794, 954, 1060, 1619, 1798-1799, 1809-1810, 1812, 2065 |
| custom\_components/roommind/deprecation.py                         |       57 |        0 |    100% |           |
| custom\_components/roommind/diagnostics.py                         |      206 |        0 |    100% |           |
| custom\_components/roommind/entity.py                              |       78 |        2 |     97% |   99, 106 |
| custom\_components/roommind/errors.py                              |        6 |        0 |    100% |           |
| custom\_components/roommind/managers/\_\_init\_\_.py               |        0 |        0 |    100% |           |
| custom\_components/roommind/managers/ac\_coil\_dry\_manager.py     |      253 |        0 |    100% |           |
| custom\_components/roommind/managers/ac\_dry\_manager.py           |      206 |        0 |    100% |           |
| custom\_components/roommind/managers/air\_quality\_manager.py      |      148 |        0 |    100% |           |
| custom\_components/roommind/managers/compressor\_group\_manager.py |      363 |        4 |     99% |172, 335, 436, 467 |
| custom\_components/roommind/managers/cooling\_interlock.py         |       62 |        0 |    100% |           |
| custom\_components/roommind/managers/cover\_manager.py             |      241 |        0 |    100% |           |
| custom\_components/roommind/managers/cover\_orchestrator.py        |      303 |        1 |     99% |       218 |
| custom\_components/roommind/managers/dehumidifier\_manager.py      |      299 |        7 |     98% |99, 151, 156-158, 189-190 |
| custom\_components/roommind/managers/device\_setpoint\_tracker.py  |      154 |        0 |    100% |           |
| custom\_components/roommind/managers/ekf\_training\_manager.py     |       88 |        0 |    100% |           |
| custom\_components/roommind/managers/head\_offset\_tracker.py      |       67 |        2 |     97% |    97, 99 |
| custom\_components/roommind/managers/heat\_source\_observer.py     |      107 |        4 |     96% |21, 61, 75-76 |
| custom\_components/roommind/managers/heat\_source\_orchestrator.py |      126 |        2 |     98% |   69, 202 |
| custom\_components/roommind/managers/heating\_tariff.py            |       90 |        0 |    100% |           |
| custom\_components/roommind/managers/humidity\_manager.py          |       99 |        0 |    100% |           |
| custom\_components/roommind/managers/mold\_manager.py              |      125 |        0 |    100% |           |
| custom\_components/roommind/managers/price\_manager.py             |       87 |        0 |    100% |           |
| custom\_components/roommind/managers/recent\_temps.py              |       66 |        0 |    100% |           |
| custom\_components/roommind/managers/residual\_heat\_tracker.py    |      202 |        4 |     98% |150, 153, 222-223 |
| custom\_components/roommind/managers/room\_fan\_manager.py         |       56 |        0 |    100% |           |
| custom\_components/roommind/managers/setback\_limit\_tracker.py    |      144 |        1 |     99% |       216 |
| custom\_components/roommind/managers/shared\_ac\_manager.py        |      126 |        1 |     99% |        51 |
| custom\_components/roommind/managers/solar\_sensor\_manager.py     |      285 |        1 |     99% |       347 |
| custom\_components/roommind/managers/valve\_manager.py             |      119 |        0 |    100% |           |
| custom\_components/roommind/managers/weather\_manager.py           |       59 |        0 |    100% |           |
| custom\_components/roommind/managers/window\_manager.py            |      103 |        0 |    100% |           |
| custom\_components/roommind/repairs.py                             |       31 |        1 |     97% |        23 |
| custom\_components/roommind/sensor.py                              |       59 |        0 |    100% |           |
| custom\_components/roommind/services/\_\_init\_\_.py               |        0 |        0 |    100% |           |
| custom\_components/roommind/services/analytics\_service.py         |      238 |        0 |    100% |           |
| custom\_components/roommind/services/analytics\_stats.py           |      205 |        4 |     98% |80, 109, 117, 159 |
| custom\_components/roommind/services/model\_backtest.py            |       77 |        0 |    100% |           |
| custom\_components/roommind/store.py                               |      296 |        0 |    100% |           |
| custom\_components/roommind/switch.py                              |      108 |        0 |    100% |           |
| custom\_components/roommind/utils/\_\_init\_\_.py                  |        0 |        0 |    100% |           |
| custom\_components/roommind/utils/area\_utils.py                   |       24 |        0 |    100% |           |
| custom\_components/roommind/utils/device\_utils.py                 |      211 |        0 |    100% |           |
| custom\_components/roommind/utils/history\_store.py                |      190 |        2 |     99% |   102-103 |
| custom\_components/roommind/utils/mold\_utils.py                   |       34 |        0 |    100% |           |
| custom\_components/roommind/utils/notification\_texts.py           |       14 |        0 |    100% |           |
| custom\_components/roommind/utils/notification\_utils.py           |      126 |        0 |    100% |           |
| custom\_components/roommind/utils/presence\_utils.py               |       67 |        0 |    100% |           |
| custom\_components/roommind/utils/price\_utils.py                  |      201 |        2 |     99% |   90, 176 |
| custom\_components/roommind/utils/reusable\_schedule.py            |      116 |        3 |     97% |145, 152, 168 |
| custom\_components/roommind/utils/schedule\_utils.py               |      358 |        0 |    100% |           |
| custom\_components/roommind/utils/sensor\_utils.py                 |       29 |        1 |     97% |        25 |
| custom\_components/roommind/utils/settings\_resolver.py            |       55 |        0 |    100% |           |
| custom\_components/roommind/utils/temp\_utils.py                   |       26 |        0 |    100% |           |
| custom\_components/roommind/websocket/\_\_init\_\_.py              |       26 |        0 |    100% |           |
| custom\_components/roommind/websocket/common.py                    |       41 |        1 |     98% |        52 |
| custom\_components/roommind/websocket/model.py                     |       84 |        0 |    100% |           |
| custom\_components/roommind/websocket/overrides.py                 |       83 |        0 |    100% |           |
| custom\_components/roommind/websocket/rooms.py                     |      242 |        6 |     98% |678-685, 692-699, 856, 886 |
| custom\_components/roommind/websocket/schedules.py                 |       69 |        5 |     93% |72, 92, 126-128 |
| custom\_components/roommind/websocket/settings.py                  |       97 |        2 |     98% |   315-318 |
| **TOTAL**                                                          | **14381** |  **204** | **99%** |           |


## Setup coverage badge

Below are examples of the badges you can use in your main branch `README` file.

### Direct image

[![Coverage badge](https://raw.githubusercontent.com/zomk3/roommindm/python-coverage-comment-action-data/badge.svg)](https://htmlpreview.github.io/?https://github.com/zomk3/roommindm/blob/python-coverage-comment-action-data/htmlcov/index.html)

This is the one to use if your repository is private or if you don't want to customize anything.

### [Shields.io](https://shields.io) Json Endpoint

[![Coverage badge](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/zomk3/roommindm/python-coverage-comment-action-data/endpoint.json)](https://htmlpreview.github.io/?https://github.com/zomk3/roommindm/blob/python-coverage-comment-action-data/htmlcov/index.html)

Using this one will allow you to [customize](https://shields.io/endpoint) the look of your badge.
It won't work with private repositories. It won't be refreshed more than once per five minutes.

### [Shields.io](https://shields.io) Dynamic Badge

[![Coverage badge](https://img.shields.io/badge/dynamic/json?color=brightgreen&label=coverage&query=%24.message&url=https%3A%2F%2Fraw.githubusercontent.com%2Fzomk3%2Froommindm%2Fpython-coverage-comment-action-data%2Fendpoint.json)](https://htmlpreview.github.io/?https://github.com/zomk3/roommindm/blob/python-coverage-comment-action-data/htmlcov/index.html)

This one will always be the same color. It won't work for private repos. I'm not even sure why we included it.

## What is that?

This branch is part of the
[python-coverage-comment-action](https://github.com/marketplace/actions/python-coverage-comment)
GitHub Action. All the files in this branch are automatically generated and may be
overwritten at any moment.