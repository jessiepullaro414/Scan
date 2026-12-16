"""The assistant (docs/AI_PLAN.md): a language model that explains, guides and suggests, in words.

It never changes a measurement and never makes up a surface (AI_PLAN section 1): every number it says comes from
the app, and :mod:`ohs.assist.doctor` drops any sentence whose numbers it cannot find in the facts it was given.

* :mod:`ohs.assist.settings`: which provider (off, a local model, Claude, ChatGPT), its address and model.
* :mod:`ohs.assist.keys`: the API keys, kept with Windows' data protection (DPAPI), never in a project or a log.
* :mod:`ohs.assist.client`: one ``chat`` call for every provider.
* :mod:`ohs.assist.doctor`: the scan doctor (AI_PLAN 3.1).

Off by default; with it off, nothing here makes a network request.
"""
