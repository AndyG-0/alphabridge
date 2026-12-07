import type { Owner, Profile } from '../api/client'

type Who = Pick<Profile, 'name' | 'spouse_name' | 'spouse_age'> | null | undefined

/** The spouse's name when a spouse is set in the profile, else ''. */
export const spouseName = (p: Who) => (p?.spouse_age ? p.spouse_name || 'Spouse' : '')

/** Whose an account is, as a possessive: "Mine", "Sam's", "Joint". */
export function ownerLabels(p: Who): Record<Owner, string> {
  const spouse = spouseName(p)
  return { SELF: 'Mine', SPOUSE: spouse ? `${spouse}'s` : "Spouse's", JOINT: 'Joint' }
}
