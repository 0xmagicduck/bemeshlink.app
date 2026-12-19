// Buttons of the Chirp identity: the sun flat carries black text (main action), plain buttons sit on
// a hairline of ink, quiet ones are text with a hover plate. 4 px radius, no shadow.
import { Slot } from "radix-ui";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "../cn";

export const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded font-semibold select-none " +
  "transition-[background-color,color,border-color,transform] duration-150 ease-chirp active:translate-y-px " +
  "disabled:pointer-events-none disabled:opacity-40 [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        solid: "bg-sun text-on-sun hover:bg-[color-mix(in_oklab,var(--sun),#000_8%)]",
        plain: "border border-ink/80 text-ink hover:bg-surface-2",
        quiet: "text-ink hover:bg-surface-2",
        slab: "text-on-slab hover:bg-white/10",
      },
      size: { sm: "h-8 px-2.5 text-xs", md: "h-10 px-3.5 text-sm", touch: "h-11 px-4 text-sm", icon: "size-10" },
    },
    defaultVariants: { variant: "plain", size: "md" },
  },
);

type Props = React.ComponentProps<"button"> & VariantProps<typeof buttonVariants> & { asChild?: boolean };

export function Button({ className, variant, size, asChild, ...props }: Props) {
  const Comp = asChild ? Slot.Root : "button";
  return <Comp className={cn(buttonVariants({ variant, size }), className)} {...props} />;
}
