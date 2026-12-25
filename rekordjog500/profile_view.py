"""The profile bar of the window and everything that saves pad and jog settings.

Every change is saved at once into the profile in use. The bridge sees the new file and takes it over as soon as no
pad is held and the jog wheels are quiet (live_settings.py), so nothing can hang.
"""

import tkinter as tk
from tkinter import filedialog

from . import profiles
from . import settings as settings_file
from . import widgets as w
from .errors import describe
from .texte import t

SAVED_MS = 1800          # how long "Saved" is shown
SETTLE_MS = 350          # a slider is saved when it has been still for this long


class ProfileBar:
    """Mixed into the window (App)."""

    def build_profile_bar(self, parent):
        px = w.look(parent).px
        bar = tk.Frame(parent, bg=w.BG)
        self.fixed(w.Label(bar, "text", w.MUTED), "profile.label").pack(side="left", padx=(0, px(12)))
        self.profile_box = w.Select(bar, 190)
        self.profile_box.pack(side="left")
        self.profile_box.bind("<<ComboboxSelected>>", lambda _event: self.profile_chosen())
        self.profile_new = w.Button(bar, icon="plus", command=self.new_profile, height=44, minwidth=44)
        self.profile_new.pack(side="left", padx=(px(8), 0))
        self.profile_more = w.Button(bar, icon="more", command=self.open_profile_menu, height=44, minwidth=44)
        self.profile_more.pack(side="left", padx=(px(8), 0))
        return bar

    # ---- saving --------------------------------------------------------------------------------
    def settings_now(self):
        """(settings to build on, label of the copy the file needs first or None)."""
        current, notice, _usable = settings_file.load_checked(self.settings_path)
        if notice:
            return self.saved, "damaged"
        if current.profile:
            return profiles.reconcile(current, t("profile.mine")), None
        return self.saved, "before-profiles"            # (nothing is copied when there is no file yet)

    def update_settings(self, step):
        """Save what `step(settings)` returns. False: it was not possible (the user knows why), nothing changed."""
        current, copy_first = self.settings_now()
        try:
            changed = step(current)
        except profiles.ProfileError as error:
            self.inform(t("profile.title"), t(error.key))
            return False
        if changed == current and self.settings_path.exists():
            self.saved = current
            return True
        try:
            if copy_first:
                settings_file.keep_copy(self.settings_path, copy_first)
            settings_file.save(changed, self.settings_path)
        except OSError as error:
            self.inform(t("win.dlg.save_failed.title"), t("win.dlg.save_failed.text", error=error))
            return False
        self.saved = changed
        return True

    def save_section(self, **changes):
        """Settings that belong to no profile (language, Rekordbox, start with Windows ...)."""
        from dataclasses import replace

        return self.update_settings(lambda settings: replace(settings, **changes))

    def start_profiles(self):
        """Once at start: the values in use get a profile. An older settings file is copied before it is changed."""
        current, notice, usable = settings_file.load_checked(self.settings_path)
        if notice:
            self.log_line(notice)
        self.saved = profiles.reconcile(current, t("profile.mine"))
        if not usable or self.saved == current or not self.settings_path.exists():
            return                                      # nothing to change, or a file only the user can repair
        try:
            settings_file.keep_copy(self.settings_path, "damaged" if notice else
                                    "backup" if current.profile else "before-profiles")
            settings_file.save(self.saved, self.settings_path)
        except OSError as error:
            self.log_line(t("win.log.profile_failed", error=describe(error)))
            return
        self.log_line(t("win.log.profile_first", name=self.saved.profile))

    def change(self, **changes):
        """A pad or jog setting was changed by the user: save it now."""
        before = self.saved.profile
        old = profiles.values(self.saved)
        done = self.update_settings(lambda settings: profiles.change(
            settings, t("profile.copy", name=settings.profile), **changes))
        if not done:
            self.show_values()                          # the window shows what is really saved
        elif profiles.values(self.saved) != old:
            self.say_saved(None if self.saved.profile == before else self.saved.profile)
        self.render_profiles()

    def say_saved(self, copy=None):
        self.saved_var.set(t("profile.saved_copy" if copy else "profile.saved"))
        if self.saved_job is not None:
            self.root.after_cancel(self.saved_job)
        self.saved_job = self.root.after(SAVED_MS * (2 if copy else 1), self.hide_saved)

    def hide_saved(self):
        self.saved_job = None
        self.saved_var.set("")

    def pads_changed(self):
        self.change(pad_slots=self.current_pads())

    def cycle_ticked(self):
        self.change(page_cycle=bool(self.cycle_var.get()))

    def scroll_ticked(self):
        self.change(scroll_display=bool(self.scroll_var.get()))

    def jog_changed(self):
        """A slider moves: show the value now, save when it stands still."""
        self.render_jog()
        if self.jog_job is not None:
            self.root.after_cancel(self.jog_job)
            self.jog_job = None
        if (int(self.percent.get()), int(self.bend.get())) != (self.saved.search_percent, self.saved.bend_percent):
            self.jog_job = self.root.after(SETTLE_MS, self.save_jog)

    def save_jog(self):
        """Also called before anything that must not lose a slider still moving."""
        if self.jog_job is None:
            return
        self.root.after_cancel(self.jog_job)
        self.jog_job = None
        self.change(search_percent=int(self.percent.get()), bend_percent=int(self.bend.get()))

    # ---- showing -------------------------------------------------------------------------------
    def show_values(self):
        """Every field shows the saved values (nothing is saved by this)."""
        self.set_pads(self.saved.pad_slots)
        self.cycle_var.set(self.saved.page_cycle)
        self.scroll_var.set(self.saved.scroll_display)
        self.percent.set(self.saved.search_percent)
        self.bend.set(self.saved.bend_percent)
        self.render_jog()
        self.render_profiles()

    def render_profiles(self):
        names = profiles.names(self.saved)
        self.profile_box.configure(values=names)
        self.profile_box.current(names.index(self.saved.profile))
        # Without the first switch only a key that carries the second half itself (Beat Loop 2) turns the display.
        useful = self.saved.page_cycle or "beat_loop_2" in self.saved.pad_slots
        self.scroll_switch.state(["!disabled"] if useful else ["disabled"])
        self.scroll_name.configure(fg=w.TEXT if useful else w.GREY)
        self.scroll_note.configure(fg=w.MUTED if useful else w.GREY)

    # ---- the profiles --------------------------------------------------------------------------
    def profile_step(self, step):
        """Save a moving slider first, then do `step`; the window shows the result."""
        self.save_jog()
        before = self.saved.profile
        done = self.update_settings(step)
        self.show_values()
        if done and self.saved.profile != before:
            self.log_line(t("win.log.profile_now", name=self.saved.profile))
        return done

    def profile_chosen(self):
        name = profiles.names(self.saved)[self.profile_box.current()]
        self.profile_step(lambda settings: profiles.switch(settings, name))

    def named_step(self, title, suggestion, step):
        """Ask for a name until it can be used or the user cancels."""
        self.save_jog()
        name = suggestion
        while (name := self.ask_name(t(title), t("profile.ask_name"), name)) is not None:
            try:
                step(self.settings_now()[0], name)
            except profiles.ProfileError as error:
                self.inform(t(title), t(error.key))
                continue
            return self.profile_step(lambda settings: step(settings, name))
        return False

    def new_profile(self):
        self.named_step("profile.new", profiles.free_name(self.saved, t("profile.mine")), profiles.create)

    def rename_profile(self):
        if not profiles.is_fixed(self.saved.profile):
            self.named_step("profile.rename", self.saved.profile, profiles.rename)

    def delete_profile(self):
        name = self.saved.profile
        if not profiles.is_fixed(name) and self.ask(t("profile.delete"), t("profile.ask_delete", name=name)):
            self.profile_step(profiles.delete)

    def export_profile(self):
        self.save_jog()
        path = self.choose_save(profiles.public_name(self.saved.profile) + profiles.SUFFIX)
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(profiles.export_text(self.saved))
        except OSError as error:
            self.log_line(t("win.log.export_failed", error=describe(error)))
            self.inform(t("profile.export"), t("profile.export_failed"))
            return
        self.say_saved()

    def import_profile(self):
        path = self.choose_open()
        if not path:
            return
        try:
            profile = profiles.import_file(path)
        except profiles.ProfileError as error:
            self.inform(t("profile.import"), t(error.key) + " " + t("profile.nothing_changed"))
            return
        self.profile_step(lambda settings: profiles.add(settings, profile))

    def open_profile_menu(self):
        items = self.profile_menu()
        w.ListPopup(self.profile_more, [(t(key), on) for key, _command, on in items], None,
                    lambda index: items[index][1](), right=True)

    def profile_menu(self):
        """(text key, what it does, possible now) of the entries behind the three dots."""
        own = not profiles.is_fixed(self.saved.profile)
        return [("profile.rename", self.rename_profile, own), ("profile.delete", self.delete_profile, own),
                ("profile.export", self.export_profile, True), ("profile.import", self.import_profile, True)]

    # ---- asking (stand-ins in the tests) -------------------------------------------------------
    def ask_for_name(self, title, text, suggestion):
        return w.Dialog(self.root, title, text, [(t("dlg.cancel"), None, "normal"), (t("dlg.ok"), True, "accent")],
                        entry=suggestion).run()

    def choose_save_file(self, name):
        return filedialog.asksaveasfilename(parent=self.root, title=t("profile.export"), initialfile=name,
                                            defaultextension=profiles.SUFFIX, filetypes=self.profile_files())

    def choose_open_file(self):
        return filedialog.askopenfilename(parent=self.root, title=t("profile.import"), filetypes=self.profile_files())

    @staticmethod
    def profile_files():
        return [(t("profile.file_type"), "*" + profiles.SUFFIX)]
