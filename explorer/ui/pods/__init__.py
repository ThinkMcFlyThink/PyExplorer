"""
The Pods window: every Pod there is, as cards, and what is in the one that was picked at the side.

    tab.py        PodsTab: which cards there are, reading the Pods, and what the buttons do
    cards.py      the cards: a picture of what is in a Pod, its name, and whether all its originals are there
    contents.py   the panel at the side: the links of one Pod, each with the place of its original
    lost.py       originals that aren't where they were: where they may be now, and links to there

What is in a Pod is read by services/pod_info.py; lost ones are looked for by services/pod_finder.py.
"""
