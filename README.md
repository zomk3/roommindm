# Repository Coverage

[Full report](https://htmlpreview.github.io/?https://github.com/zomk3/roommindm/blob/python-coverage-comment-action-data/htmlcov/index.html)

| Name                                                               |    Stmts |     Miss |   Cover |   Missing |
|------------------------------------------------------------------- | -------: | -------: | ------: | --------: |
| custom\_components/roommind/\_\_init\_\_.py                        |      179 |       32 |     82% |135-136, 139-146, 151-168, 200-201, 204-214, 260, 278-279, 301-302 |
| custom\_components/roommind/binary\_sensor.py                      |       60 |        0 |    100% |           |
| custom\_components/roommind/climate.py                             |      547 |       21 |     96% |183-192, 197-206, 832, 878, 880, 882, 885, 889-896, 902, 916 |
| custom\_components/roommind/config\_flow.py                        |        9 |        0 |    100% |           |
| custom\_components/roommind/const.py                               |      376 |        0 |    100% |           |
| custom\_components/roommind/control/\_\_init\_\_.py                |        0 |        0 |    100% |           |
| custom\_components/roommind/control/analytics\_simulator.py        |      287 |        2 |     99% |   97, 130 |
| custom\_components/roommind/control/direct\_valve.py               |      243 |        0 |    100% |           |
| custom\_components/roommind/control/mpc\_controller.py             |     2139 |       57 |     97% |380, 558-559, 565-566, 578-588, 1193-1195, 1419-1420, 1429-1430, 1834, 1919, 2868, 3111, 3114, 3244-3246, 3272-3274, 3276-3287, 3330, 3543-3545, 3641-3643, 3675-3677, 4239, 4251-4258, 4314, 4335, 4477, 4479, 4490, 4492, 4497, 4502, 4524, 4526 |
| custom\_components/roommind/control/mpc\_optimizer.py              |      600 |        4 |     99% |925, 1036, 1184, 1316 |
| custom\_components/roommind/control/residual\_heat.py              |       65 |        1 |     98% |        85 |
| custom\_components/roommind/control/solar.py                       |       83 |        1 |     99% |        75 |
| custom\_components/roommind/control/thermal\_model.py              |      637 |        2 |     99% | 603, 1487 |
| custom\_components/roommind/coordination/\_\_init\_\_.py           |        0 |        0 |    100% |           |
| custom\_components/roommind/coordination/humidity.py               |      153 |        0 |    100% |           |
| custom\_components/roommind/coordination/learning.py               |      303 |        3 |     99% |468-469, 520 |
| custom\_components/roommind/coordination/lifecycle.py              |      304 |        0 |    100% |           |
| custom\_components/roommind/coordination/master\_devices.py        |      687 |       27 |     96% |85-86, 148, 155, 161, 408, 413-418, 422, 450, 688, 724-725, 743-744, 783, 873, 975, 1126-1127, 1146, 1212-1213, 1235-1240, 1257-1258 |
| custom\_components/roommind/coordination/overrides.py              |       72 |        0 |    100% |           |
| custom\_components/roommind/coordination/prices.py                 |       39 |        1 |     97% |        56 |
| custom\_components/roommind/coordination/room\_state.py            |       92 |        0 |    100% |           |
| custom\_components/roommind/coordination/sensors.py                |       96 |        0 |    100% |           |
| custom\_components/roommind/coordination/setpoints.py              |      441 |       21 |     95% |310, 389-391, 398-399, 430-431, 470, 476-479, 527, 533-534, 592, 676-677, 727, 800 |
| custom\_components/roommind/coordination/shared.py                 |       36 |        0 |    100% |           |
| custom\_components/roommind/coordination/targets.py                |      124 |        0 |    100% |           |
| custom\_components/roommind/coordinator.py                         |     1039 |       31 |     97% |523-524, 533, 541-546, 555-557, 619, 923, 1021-1024, 1041-1044, 1147, 1271, 1534, 1978, 2055, 2200-2201, 2203, 2547 |
| custom\_components/roommind/deprecation.py                         |       57 |        0 |    100% |           |
| custom\_components/roommind/diagnostics.py                         |      216 |        0 |    100% |           |
| custom\_components/roommind/entity.py                              |       78 |        2 |     97% |   99, 106 |
| custom\_components/roommind/errors.py                              |        6 |        0 |    100% |           |
| custom\_components/roommind/managers/\_\_init\_\_.py               |        0 |        0 |    100% |           |
| custom\_components/roommind/managers/ac\_coil\_dry\_manager.py     |      297 |        0 |    100% |           |
| custom\_components/roommind/managers/ac\_dry\_manager.py           |      212 |        0 |    100% |           |
| custom\_components/roommind/managers/air\_quality\_manager.py      |      148 |        0 |    100% |           |
| custom\_components/roommind/managers/battery\_manager.py           |      214 |        0 |    100% |           |
| custom\_components/roommind/managers/boost\_limit\_tracker.py      |      144 |        0 |    100% |           |
| custom\_components/roommind/managers/circulation\_manager.py       |      198 |        0 |    100% |           |
| custom\_components/roommind/managers/command\_backoff.py           |       53 |        0 |    100% |           |
| custom\_components/roommind/managers/compressor\_group\_manager.py |      507 |        4 |     99% |216, 389, 622, 662 |
| custom\_components/roommind/managers/cooling\_interlock.py         |       62 |        0 |    100% |           |
| custom\_components/roommind/managers/cover\_manager.py             |      241 |        0 |    100% |           |
| custom\_components/roommind/managers/cover\_orchestrator.py        |      306 |        4 |     99% |223, 698-700 |
| custom\_components/roommind/managers/damper\_manager.py            |      270 |        1 |     99% |       334 |
| custom\_components/roommind/managers/dehumidifier\_manager.py      |      299 |        7 |     98% |99, 151, 156-158, 189-190 |
| custom\_components/roommind/managers/device\_response\_manager.py  |       47 |        0 |    100% |           |
| custom\_components/roommind/managers/device\_setpoint\_tracker.py  |      214 |        0 |    100% |           |
| custom\_components/roommind/managers/ekf\_training\_manager.py     |       89 |        0 |    100% |           |
| custom\_components/roommind/managers/external\_heat\_manager.py    |      100 |        0 |    100% |           |
| custom\_components/roommind/managers/head\_offset\_tracker.py      |       77 |        1 |     99% |       108 |
| custom\_components/roommind/managers/heat\_source\_observer.py     |      107 |        4 |     96% |21, 61, 75-76 |
| custom\_components/roommind/managers/heat\_source\_orchestrator.py |      147 |        5 |     97% |83-90, 126, 138 |
| custom\_components/roommind/managers/heating\_fault\_manager.py    |      139 |        0 |    100% |           |
| custom\_components/roommind/managers/heating\_tariff.py            |       90 |        0 |    100% |           |
| custom\_components/roommind/managers/humidity\_manager.py          |      101 |        0 |    100% |           |
| custom\_components/roommind/managers/master\_setpoint.py           |       43 |        0 |    100% |           |
| custom\_components/roommind/managers/mold\_manager.py              |      161 |        0 |    100% |           |
| custom\_components/roommind/managers/price\_manager.py             |       87 |        0 |    100% |           |
| custom\_components/roommind/managers/recent\_temps.py              |       66 |        0 |    100% |           |
| custom\_components/roommind/managers/residual\_heat\_tracker.py    |      202 |        4 |     98% |150, 153, 222-223 |
| custom\_components/roommind/managers/room\_fan\_manager.py         |       56 |        0 |    100% |           |
| custom\_components/roommind/managers/setback\_limit\_tracker.py    |      147 |        1 |     99% |       228 |
| custom\_components/roommind/managers/shared\_ac\_manager.py        |      126 |        1 |     99% |        51 |
| custom\_components/roommind/managers/shared\_device\_arbiter.py    |      263 |        3 |     99% |215, 356, 378 |
| custom\_components/roommind/managers/shared\_device\_controller.py |      385 |       15 |     96% |159, 260, 409-410, 483-484, 589-590, 607-612, 655-656, 674 |
| custom\_components/roommind/managers/solar\_sensor\_manager.py     |      291 |        1 |     99% |       360 |
| custom\_components/roommind/managers/valve\_manager.py             |      123 |        3 |     98% |219, 227-228 |
| custom\_components/roommind/managers/weather\_manager.py           |       59 |        0 |    100% |           |
| custom\_components/roommind/managers/window\_manager.py            |      103 |        0 |    100% |           |
| custom\_components/roommind/repairs.py                             |       31 |        1 |     97% |        23 |
| custom\_components/roommind/sensor.py                              |       59 |        0 |    100% |           |
| custom\_components/roommind/services/\_\_init\_\_.py               |        0 |        0 |    100% |           |
| custom\_components/roommind/services/analytics\_service.py         |      234 |        0 |    100% |           |
| custom\_components/roommind/services/analytics\_stats.py           |      205 |        4 |     98% |81, 110, 118, 160 |
| custom\_components/roommind/services/model\_backtest.py            |       77 |        0 |    100% |           |
| custom\_components/roommind/store.py                               |      349 |        0 |    100% |           |
| custom\_components/roommind/switch.py                              |      116 |        0 |    100% |           |
| custom\_components/roommind/utils/\_\_init\_\_.py                  |        0 |        0 |    100% |           |
| custom\_components/roommind/utils/area\_utils.py                   |       37 |        6 |     84% | 60-64, 67 |
| custom\_components/roommind/utils/device\_utils.py                 |      280 |        0 |    100% |           |
| custom\_components/roommind/utils/heat\_source\_mode.py            |       48 |        1 |     98% |        68 |
| custom\_components/roommind/utils/history\_store.py                |      190 |        2 |     99% |   106-107 |
| custom\_components/roommind/utils/mold\_utils.py                   |       34 |        0 |    100% |           |
| custom\_components/roommind/utils/notification\_texts.py           |       14 |        0 |    100% |           |
| custom\_components/roommind/utils/notification\_utils.py           |      147 |        0 |    100% |           |
| custom\_components/roommind/utils/presence\_utils.py               |       67 |        0 |    100% |           |
| custom\_components/roommind/utils/price\_utils.py                  |      231 |        3 |     99% |99, 207, 221 |
| custom\_components/roommind/utils/quiet\_hours\_utils.py           |       37 |        0 |    100% |           |
| custom\_components/roommind/utils/reusable\_schedule.py            |      116 |        3 |     97% |145, 152, 168 |
| custom\_components/roommind/utils/schedule\_utils.py               |      387 |        3 |     99% |   580-582 |
| custom\_components/roommind/utils/sensor\_utils.py                 |       45 |        1 |     98% |        31 |
| custom\_components/roommind/utils/settings\_resolver.py            |       55 |        0 |    100% |           |
| custom\_components/roommind/utils/temp\_utils.py                   |       26 |        0 |    100% |           |
| custom\_components/roommind/websocket/\_\_init\_\_.py              |       30 |        0 |    100% |           |
| custom\_components/roommind/websocket/common.py                    |       41 |        1 |     98% |        52 |
| custom\_components/roommind/websocket/model.py                     |       84 |        0 |    100% |           |
| custom\_components/roommind/websocket/overrides.py                 |      142 |       15 |     89% |235-236, 238-245, 276-277, 279-282, 289-292, 300, 320-321, 328 |
| custom\_components/roommind/websocket/rooms.py                     |      347 |       11 |     97% |323, 329, 817-824, 831-838, 1030, 1033, 1051, 1161, 1191 |
| custom\_components/roommind/websocket/schedules.py                 |       69 |        5 |     93% |72, 92, 126-128 |
| custom\_components/roommind/websocket/settings.py                  |      103 |        2 |     98% |   347-350 |
| **TOTAL**                                                          | **18743** |  **317** | **98%** |           |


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