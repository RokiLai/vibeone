    // Display labels are separate from the profile identifiers used in requests.
    function profileEmail(profile) {
      return profile && profile.logged_in ? String(profile.email || '').trim() : '';
    }

    function profileLabel(profile) {
      return profileEmail(profile) || profileDisplayName(profile.name);
    }

    function profileTooltip(profile) {
      return `账号: ${profile.name}`;
    }

    function profileDuplicateTag(profile) {
      return profile.duplicate_of ? '<span class="text-amber-300 shrink-0">重复</span>' : '';
    }

    function profileHeaderIdentity(name, profiles, currentEmail) {
      const profile = profiles.find((p) => p.name === name)
        || (name === 'default' && profiles.find((p) => p.name === 'agy'));
      const email = profile ? profileEmail(profile) : currentEmail;
      const unknown = !name || (name === 'default' && !email && !profile);
      const label = email || profileDisplayName(name);
      return { unknown, label, text: unknown ? '未登录' : email || `账号: ${label}` };
    }
