"""Blu's messenger (`blu-reach`): it reads the admin's mail and messages to Blu, and answers the admin, nobody else.

Blu takes instructions from, and reports to, the admin only (Siam, 3 Nov 2026). Blu's own accounts and who the admin
is are set in Blu AOS's Settings › Accounts; the messenger reads them from the vault (account:directory and each
service's secret, whose one reader is this account). It never reads anything else of Blu's.
"""
